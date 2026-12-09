# SDIX Architecture and Performance Map

Status: assessment only. No changes were made.
Companion documents: `SDIX_TECHNOLOGY_INVENTORY.md`, `SDIX_PERFORMANCE_AUDIT.md`.

## 1. Scope

This document maps the end-to-end architecture and the paths where latency, CPU, memory, database work, storage I/O, or network round trips are spent. It separates:

- **Observed** architecture from source.
- **Classified** hot paths by dominant resource.
- **Measured** evidence, where available.
- **Hypotheses** that require instrumentation.

It deliberately excludes a redesign. The recommended target architecture is in `SDIX_TECHNOLOGY_DECISIONS.md` and `SDIX_OPTIMIZATION_ROADMAP.md`.

## 2. System context

```
Browser / API client
        |
        v
External TLS terminator / web server (not in repository)
        |
        v
Django 5.2 WSGI process
  - security + request-body middleware
  - session / API-key authentication
  - DRF views or Django template views
  - ORM / serializers / templates
        |
        +-----------> PostgreSQL 16 (authoritative)
        |
        +-----------> Redis DB 0 (cache, throttles)
        |
        +-----------> private storage (local disk or S3-compatible)
        |
        +-----------> ClamAV TCP (via scanning worker)

Celery workers (separate process, same image)
  - inspections queue: inspection, outbox dispatch, recovery,
    orphan reconciliation, transformations
  - scanning queue: ClamAV scans
  - beat: periodic dispatch/recovery/reconciliation
        |
        +-----------> PostgreSQL
        +-----------> Redis DB 1/2 (broker/result)
        +-----------> private storage
        +-----------> ClamAV
```

Trust boundaries:

- The browser and all uploaded files are untrusted.
- The web process is authenticated but not trusted to bypass domain policy.
- Workers are trusted execution environments but still re-check leases, authorization, checksums, and state transitions.
- PostgreSQL is the only authoritative state.
- Redis is disposable state (cache, throttle counters, broker messages). Losing it may lose queued work and throttle history, but must not corrupt authoritative data.
- Private storage is an object store, not a source of truth for authorization. Object keys are server-controlled and tenant-scoped.

## 3. Application composition

Django apps are cohesive domain modules, not microservices. Each app owns its models, services, serializers/views, tasks, and tests. Cross-app calls are Python function calls inside one process or one worker task; there is no network hop between domains.

Key composition rules observed:

- `intake` owns upload reservation, quarantine, scanning handoff, and orphan reconciliation.
- `inspection` owns bounded parsing, profiling, findings, and inspection leases.
- `policy` owns purpose-bound authorization, grants, decisions, and scope locks.
- `transformations` composes intake, inspection, policy, lineage, readiness, and passports through service calls.
- `analytics` reads authoritative tables and does not own write models.
- `mini_admin` is a separate administrative surface with its own session, MFA, permission checks, and audit log.

This is a modular monolith: one deployable codebase, one database, one cache, one broker, two worker queues. It is the correct shape for the current scale and constraints.

## 4. End-to-end data flows

### 4.1 Upload to quarantine

```
POST /.../datasets/{id}/versions/{id}/upload
  -> RequestBodyLimitMiddleware
  -> DRF parser (multipart or bounded JSON)
  -> DatasetUploadView
     1. validate_upload: size, extension, format, sample bytes,
        full JSON pre-parse if JSON
     2. hash_upload: stream chunks, size cap, NUL-byte check,
        UTF-8 decode check for CSV/TXT, SHA-256
     3. transaction: create Artifact(state=uploading) reservation
        with server-controlled key; commit
     4. storage.save(key, file): write full object
     5. transaction: compare-and-set state to quarantined,
        create ArtifactScanOutboxEvent, audit event; commit
  -> response includes artifact id and scan state
```

Performance characteristics:

- The upload body is read at least twice in the web process: once for validation/hash and once by storage save. For local storage that is page-cache-friendly; for S3 it is two full transfers unless the storage backend supports a streaming/multipart pass-through.
- A JSON upload is additionally fully parsed once during validation (`upload.read(max_bytes + 1)` then `json.loads`), which temporarily holds the entire document plus the parsed object in memory. The 1 MB JSON cap bounds this.
- The DB reservation is committed before the storage write, which is correct for durability and recovery. It means a failed storage write leaves an `uploading` row that recovery must clean up; this is a reliability trade-off, not a throughput bug.
- The response returns before the object is scanned. Client-visible latency is upload + DB + storage write, not scan or inspection.

### 4.2 Scanning

```
ArtifactScanOutboxEvent
  -> beat dispatch every 15 s
  -> scanning queue
  -> scan_quarantine_artifact_task
  -> claim lease / state checks
  -> ClamAV over TCP
  -> state clean/failed, audit event
```

Performance characteristics:

- Queue latency has a floor set by the 15 s dispatch interval. That is a product decision, not a bug.
- ClamAV scanning is network- and CPU-bound outside Python. The `scanning` worker is isolated from the `inspections` worker, so a large scan cannot directly starve inspection.
- Worker concurrency is `1` per queue in compose. One long scan serializes all scans in that container. At low volume this is acceptable; at higher volume it is a throughput ceiling.

### 4.3 Inspection

```
clean artifact
  -> inspection task (inspections queue)
  -> claim/lease, state checks
  -> inspect_artifact
       - size check
       - CSV: stream into SpooledTemporaryFile (1 MB memory,
         then disk), hash/UTF-8/width-validate while reading
       - JSON: read full content into memory and parse
       - enforce 25,000 rows / 100 columns
       - profile columns (numeric inference, quantiles, text metrics)
       - duplicate detection (CSV: tuple-row set; JSON: canonical JSON)
       - return summary + findings
  -> transaction: mark run completed, bulk_create findings, audit
  -> optional downstream readiness/passport/verification
```

This is the dominant measured hot path. CSV is CPU-bound in profiling and memory-bound because duplicate detection retains every full row tuple and the schema/statistics structures grow with rows × columns. JSON is additionally memory-bound by the full document, parsed records, and column transposition. The worker also re-reads the artifact and verifies its checksum after the upload path already hashed it; CSV combines the verification hash with the streaming read, while JSON reads and hashes the content again.

### 4.4 Transformations

```
proposal -> approval -> queue execution
  -> claim execution lease
  -> re-check authorization
  -> read source bytes
  -> CSV parse -> operation -> CSV write
  -> stage output object in private storage
  -> verify staged output checksum/size
  -> create output artifact/version
  -> run inspection on output
  -> verify inspection provenance
  -> record lineage, readiness, passport, comparison
```

Transformations reuse the same bounded tabular approach as inspection (`csv.reader`, in-memory `StringIO`, `csv.writer`, `ContentFile`). They add full-file reads, a second storage write, a subsequent inspection, and lineage/readiness writes. This is acceptable for bounded 20 MB artifacts but multiplies I/O and CPU per execution. It is not a candidate for a separate service.

### 4.5 Policy evaluation

```
actor + dataset + action + purpose
  -> evaluate_access
     - acquire per-scope lock
     - load candidate grants
     - evaluate membership, grant, approval, expiry, purpose
     - persist PolicyDecision
     - write audit event in the same transaction
     - hold scope lock until protected operation commits
```

Performance characteristics:

- This path is intentionally serialized per `(organization, dataset, action, purpose)` scope. The lock is a correctness feature that prevents time-of-check/time-of-use races. It is not a scaling bug, but it does bound concurrent writes for the same scope.
- Reads are indexed by the grant scope index. The path is database-bound, with a small amount of Python logic.
- Analytics must not reuse this path as an access-control shortcut. Analytics views perform their own membership/scope checks and must never become an authorization oracle.

### 4.6 Organization analytics

```
GET /organizations/{org}/analytics/{purpose}/
  -> API-key or session authentication
  -> membership/scope check
  -> build_*_analytics
     - parse bounded date range
     - live aggregate queries on Artifact / InspectionRun /
       ReadinessAssessment / Claim / EvidenceItem / ClaimAssessment
     - Python post-processing for buckets, labels, reasons
     - optional cache (default 0 s)
  -> JSON response
```

Performance characteristics:

- Read-only, tenant-scoped, and bounded by date range and query caps.
- Multiple aggregate queries per request. Cost grows with the number of rows in the selected period and with table size for unindexed filters.
- Readiness and trust analytics add Python-side counting and label mapping; trust uses correlated subqueries to pick the latest assessment per claim.
- Cache is off by default, so repeated dashboard loads repeat the same work.
- There is no analytics database, materialized view, or precomputed read model. This is consistent with the rebuildable-read-model principle but leaves live-query cost in the request path.

### 4.7 Mini-admin and Django-admin analytics

```
mini-admin session + MFA
  -> dashboard / analytics view
  -> build_dashboard_summary or build_dashboard_analytics
     - global counts across users, orgs, datasets, projects
     - time-bucketed counts for several models
     - artifact/inspection totals and averages
     - previous-period comparison
     - 60 s cache on the analytics report
  -> Django template or CSV
```

Performance characteristics:

- Cross-tenant by design, restricted to platform staff.
- Several independent `count()`/`aggregate()` queries plus grouped time-series queries. The 60 s cache absorbs repeated loads but not first loads or cache misses.
- CSV export runs the same report build and then streams a small response; it is not a separate query path.
- Templates are server-rendered; charts are CSS/HTML or small inline data, not a client-side charting runtime.

### 4.8 Lineage ingestion and coverage

```
POST /.../lineage/events/
  -> resolve organization (API key or session)
  -> OpenLineage serializer validation
  -> dedupe by event hash per organization
  -> create LineageEvent, dataset nodes, event-dataset observations
  -> audit event

GET /.../lineage/coverage/
  -> load nodes and observations for organization
  -> compute mapped/unmapped counts
  -> for each mapped node, query latest dataset version
  -> for each unmapped node, count observations (per node)
  -> build pipeline-run completeness in Python from all events
  -> return coverage + truncated lists
```

Performance characteristics:

- Ingestion is write-bound and benefits from the unique event-hash constraint.
- Coverage is read-bound and Python-heavy. It loads nodes, observations, and events, then performs per-node queries for latest versions and observation counts. The lists are truncated to 100, but the underlying scans are not paginated.
- This is a latent scalability issue for large lineage histories, not a current measured bottleneck.

### 4.9 Audit

Audit writes are append-only and occur inside the same transaction as the protected operation when correctness requires it. PostgreSQL triggers enforce append-only behavior for runtime roles. The write path is indexed for organization/time and target lookups. Audit is not on the analytics critical path, but transaction size and lock duration matter for policy decisions and transformations.

## 5. Hot path classification

| ID | Path | Dominant resource | Evidence | Confidence | Measured? |
|---|---|---|---|---|---|
| H1 | `inspect_artifact` parse/profile/dedup | CPU + memory | per-cell inference/numeric parsing/regex; tuple-row duplicate set; in-repo harness + local profile | High | Yes, synthetic local profile |
| H2 | Upload hashing + storage write | Network/storage I/O + CPU | streaming hash then full storage save | High | No end-to-end |
| H3 | Inspection checksum verification | CPU + storage read | full re-read; CSV hashes while streaming, JSON reads fully | High | Included in H1 profile |
| H4 | API-key authentication | DB round trip + write | per-request key lookup and `last_used_at` update | High | No |
| H5 | Analytics aggregate queries | DB CPU/I/O | multiple live aggregates per request | High | No query plan evidence |
| H6 | Mini-admin dashboard counts | DB CPU/I/O | many global counts/aggregates, 60 s cache | Medium | No |
| H7 | Readiness/trust post-processing | CPU + DB | Python counters, correlated latest-assessment subqueries | Medium | No |
| H8 | Lineage coverage | DB + Python memory | loads all nodes/observations/events; per-node queries | Medium | No |
| H9 | Transformations | CPU + storage + DB | full read/write, inspection, lineage, readiness | High | No |
| H10 | Celery queue serialization | Queue latency | concurrency 1, 15 s dispatch floor, 300 s hard limit | Medium | No |
| H11 | Orphan/reconciliation scans | Storage listing + DB | periodic walks, batched lookups | Medium | No |
| H12 | Template/admin rendering | CPU + response size | server-rendered pages, large analytics templates | Low/Medium | No |

## 6. Request-path budgets and failure modes

### 6.1 Web request budget

No explicit request budget exists in code. The nearest constraints are:

- `DATA_UPLOAD_MAX_MEMORY_SIZE` = upload cap + 1 MB.
- `FILE_UPLOAD_MAX_MEMORY_SIZE` = 2.5 MB; larger files spill to a temporary file.
- JSON body cap = 1 MB; nesting depth = 64 (max 256).
- DRF page size = 25.
- Throttles: anon 30/min, user 120/min, API key 240/min, inspection 5/min, analytics 60/min.

Missing evidence: p50/p95/p99 latency and query counts for each endpoint. This requires either a staging environment or local PostgreSQL with representative data and instrumentation.

### 6.2 Worker budget

- Soft time limit 240 s, hard limit 300 s.
- 20 MB inspection cap; measured 100-column synthetic case at ~12.6 s and ~200 MB traced peak on a warm laptop. This leaves headroom under the 300 s limit for one artifact, but not for pathological 100-column files with expensive text profiling or slower hardware.
- One inspection per worker process at a time (`--concurrency=1`). Memory per concurrent artifact is therefore bounded by the worker count, but so is throughput.
- Outbox dispatch and recovery share the `inspections` queue. A backlog of long inspections delays recovery tasks (stale lease recovery, upload reservation recovery, orphan reconciliation).

### 6.3 Failure modes

| Failure | Current behavior | Performance/reliability implication |
|---|---|---|
| Worker dies mid-inspection | Lease expires; beat recovery requeues | Duplicate work, but no state corruption if transitions are fenced |
| Storage write fails after reservation | Reservation remains `uploading`; recovery cleans up | Orphan rows/objects if recovery is delayed or disabled |
| ClamAV slow/unavailable | Scan retries/dead-letters; scan queue backs up | Quarantine artifacts wait; inspection is not started |
| Redis unavailable | Cache/throttle/broker failures; production validation expects Redis | Queued work may be lost or delayed; throttles may fail closed/open depending on backend |
| PostgreSQL slow | Web and workers block; policy locks held longer | Compounding latency; connection exhaustion risk |
| Analytics range too large | Bounded by filters/caps, but still live queries | Dashboard latency grows with table size and range |
| Orphan cleanup disabled | Dry-run only | Storage grows; no correctness impact |

## 7. Data consistency and performance boundaries

- **PostgreSQL is authoritative.** There is no dual-write to an analytics store, so there is no consistency window between an operational write and an analytics read. The trade-off is that analytics pays query cost at read time.
- **Analytics is not an access-control path.** Organization analytics authorizes before querying; mini-admin analytics authorizes platform staff before aggregating. No analytics result is used to grant access.
- **Read models are rebuildable.** The analytics endpoints compute from authoritative tables. Any future precomputed read model must remain rebuildable and must not become the source of truth.
- **Native or external analytics must not own business rules.** If a columnar engine is introduced for profiling, the interpretation of findings, thresholds, and persistence remains in Python/domain services.
- **Cache keys must include tenant and purpose.** The existing analytics cache key includes organization, purpose, period, and granularity. Any new cache must preserve tenant scoping and avoid caching raw records.

## 8. Concurrency and scaling map

| Component | Scaling unit | Shared state | Current limit |
|---|---|---|---|
| Web | external web server processes/threads | PostgreSQL, Redis, storage | Not defined in repository |
| Inspections worker | process | PostgreSQL, storage | `concurrency=1` per container |
| Scanning worker | process | PostgreSQL, storage, ClamAV | `concurrency=1` per container |
| Beat | singleton | Redis/PostgreSQL | One scheduler; duplicate beat instances would duplicate periodic work |
| PostgreSQL | vertical + connections | authoritative | `conn_max_age=60`; no pooler |
| Redis | vertical | cache/throttle/broker | Single instance in compose; persistence via AOF |
| Storage | provider | objects | 20 MB object cap; no multipart use observed |

The design is scale-up friendly and scale-out awkward in two places: single-concurrency workers and per-process DB connections. Neither is a defect at current scale, but both become constraints under sustained load.

## 9. Where new technology could fit (and where it must not)

Legitimate insertion points, if measurements justify them:

1. **Inside the inspection worker, behind a Python interface.** A columnar parser/profiler could reduce CPU and memory, but only if it preserves exact finding semantics, caps, and error codes, and only if native code is isolated.
2. **Behind the JSON serializer boundary.** A faster JSON encoder/decoder could reduce cost in upload validation, duplicate-key canonicalization, and API responses. This is a narrow, low-risk benchmark candidate.
3. **As an observability sidecar/library.** Timing, query counts, queue depth, and storage latency are currently unmeasured. This is the highest-value enabling change, not a performance optimization by itself.
4. **As a rebuildable analytical read model.** A columnar store or materialized table could serve large historical aggregates, but only after live-query latency is measured and only if authorization remains in Django.

Illegitimate or premature insertion points:

- A second authoritative database, warehouse, or event bus.
- Microservices for intake, inspection, analytics, or policy.
- A JavaScript SPA or charting framework for server-rendered admin pages.
- Native code in the web request path before the Python algorithm is fixed.
- Using analytics tables or caches as an access-control decision source.

## 10. Architecture-level performance conclusions

1. The architecture is coherent and small; the main risk is concentrated in the inspection algorithm and in unmeasured database/query behavior, not in architectural sprawl.
2. The upload/inspection split is correct: web requests do not wait for scanning or profiling. The cost is duplicate full-file reads and hashing across stages.
3. PostgreSQL-backed live analytics is the right default at current scale. Caching and query tuning should be measured before any new store is considered.
4. The worker topology isolates malware scanning from inspection, but the `inspections` queue carries too many unrelated maintenance tasks. This is a queue-latency risk under backlog, not a reason to add a broker.
5. The platform has no performance telemetry. Any optimization without baseline instrumentation will be unverifiable and risks trading correctness for anecdote.
6. The recommended future architecture remains a modular Django monolith with PostgreSQL authoritative, Redis as disposable infrastructure, isolated workers, and optional rebuildable read models. No microservices, no duplicate infrastructure, no native code in the request path.

## 11. Open questions requiring evidence

- What are p50/p95/p99 latencies and DB query counts for upload, analytics, policy evaluation, lineage coverage, and admin dashboards under representative data?
- What is the actual distribution of artifact sizes, row counts, column counts, and formats in production?
- How often does the 20 MB cap bind, and how often are artifacts near 100 columns?
- What is the queue wait time and failure rate for `inspections` and `scanning`?
- How much of inspection time is parsing, profiling, duplicate detection, and hashing, respectively, at production sizes?
- What is the storage read/write latency distribution for the chosen provider?
- What is the PostgreSQL connection count and wait profile during peak load?
- Are Python 3.14 wheels available and supported for the candidate libraries at the versions under consideration? (Must be verified before any benchmark.)

These questions define the measurement plan in `SDIX_PERFORMANCE_AUDIT.md` and the approval gates in `SDIX_OPTIMIZATION_ROADMAP.md`.
