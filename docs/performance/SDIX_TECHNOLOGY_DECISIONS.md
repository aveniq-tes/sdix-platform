# SDIX Technology Decisions

Status: recommendations for architectural approval. Nothing in this document has been implemented.
Date: 2026-12-09

## 1. Decision principles

These decisions are constrained by the platform's stated architecture:

1. Django/Python remains the primary application stack.
2. PostgreSQL remains authoritative.
3. Domain services own business rules; workers call those services.
4. Authorization is central and evaluated before protected operations.
5. Analytics is never an access-control path.
6. Read models must be rebuildable and non-authoritative.
7. Native code is isolated and never in the web request path.
8. No microservices, duplicate infrastructure, or fashion-driven technology.
9. Prefer the smallest solution that passes a measured gate.
10. No performance claim without a reproducible measurement.

## 2. Ranked decision matrix

Scoring: 1 (poor) to 5 (excellent). Weighted score = evidence of SDIX problem (25%), expected benefit (25%), integration effort (15%; 5 = low effort), TCO (15%; 5 = low cost), security/reliability risk (10%; 5 = low risk), platform compatibility (10%; 5 = high compatibility).

| Rank | Candidate | Evidence | Benefit | Effort | TCO | Risk | Compat | Weighted | Decision |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---|
| 1 | Python inspection rewrite | 5 | 5 | 5 | 5 | 4 | 5 | **4.90** | **Adopt (first)** |
| 2 | Dependency-free telemetry baseline | 5 | 5 | 4 | 4 | 4 | 5 | **4.60** | **Adopt (first)** |
| 3 | PostgreSQL query/index tuning | 4 | 4 | 4 | 5 | 4 | 5 | **4.25** | **Adopt (measured)** |
| 4 | Short-TTL analytics cache | 3 | 3 | 5 | 5 | 4 | 5 | **3.90** | **Benchmark then adopt if repeated work** |
| 4 | Pin/document web server model | 3 | 3 | 5 | 5 | 4 | 5 | **3.90** | **Adopt (deployment docs/config)** |
| 6 | Celery routing/concurrency tuning | 3 | 3 | 4 | 4 | 4 | 5 | **3.60** | **Adopt after queue metrics** |
| 7 | Polars | 4 | 4 | 3 | 2 | 3 | 3 | **3.35** | **Benchmark after Python rewrite** |
| 8 | Server-rendered table/UI tuning | 1 | 2 | 5 | 5 | 5 | 5 | **3.25** | **Adopt only if measured** |
| 9 | orjson | 2 | 2 | 4 | 4 | 4 | 4 | **3.00** | **Benchmark (narrow)** |
| 9 | Prometheus client | 4 | 3 | 3 | 2 | 2 | 3 | **3.00** | **Defer; pick one telemetry path** |
| 11 | OpenTelemetry | 4 | 4 | 2 | 1 | 2 | 3 | **2.95** | **Defer/Benchmark; needs backend** |
| 12 | PostgreSQL materialized/read-model tables | 2 | 3 | 2 | 3 | 4 | 5 | **2.90** | **Defer until live analytics proven slow** |
| 13 | PyArrow | 2 | 3 | 3 | 2 | 3 | 3 | **2.60** | **Defer; use Polars first** |
| 14 | NumPy | 2 | 2 | 3 | 3 | 3 | 3 | **2.50** | **Defer** |
| 15 | PgBouncer | 2 | 2 | 3 | 2 | 3 | 4 | **2.45** | **Defer; measure connections** |
| 16 | DuckDB | 2 | 3 | 2 | 2 | 2 | 3 | **2.35** | **Defer** |
| 17 | PyO3/Rust extension | 2 | 3 | 1 | 1 | 2 | 2 | **1.95** | **Defer (last resort)** |
| 18 | Pandas | 1 | 1 | 3 | 1 | 2 | 3 | **1.60** | **Reject** |
| 19 | Cython | 1 | 2 | 1 | 1 | 2 | 2 | **1.45** | **Reject** |
| 20 | pybind11/C++ | 1 | 2 | 1 | 1 | 1 | 1 | **1.25** | **Reject** |
| 21 | Go/Rust/Java service | 1 | 1 | 1 | 1 | 1 | 1 | **1.00** | **Reject** |
| 21 | Kafka/warehouse/separate analytics DB | 1 | 1 | 1 | 1 | 1 | 1 | **1.00** | **Reject** |

The ranking is not a mandate to adopt every top item. It orders options by SDIX-specific evidence and cost. Items 1-3 are the recommended first tranche; item 4 is conditional; items 7+ are later or rejected.

`msgspec` and `Pydantic` were profiled in the comparison (§3.2-3.3) but are intentionally omitted from the ranked table: neither addresses a measured problem. `msgspec` is a **Defer** (a second serialization/validation style for bounded JSON), and `Pydantic` is a **Reject** (it duplicates DRF serializers). Adding them would imply false precision without changing any decision.

## 3. Decision records

### D-01: Fix the inspection algorithm in Python first

**Decision:** Adopt a Python-level rewrite of `inspect_artifact` before any new parsing library.

**Problem:** Measured 11.7-12.7 s and ~200 MB traced peak for a 14.87 MB, 20k-row, 100-column CSV; per-cell `_infer`, `_as_number`, regex checks, and duplicate-row retention dominate.

**Context:** The current working tree already streams CSV into a spooled temporary file, hashes during the read, and uses tuple-row duplicate detection. The repository benchmark harness reports the current path at 5.34 s vs 5.82 s for a materialized reference on 5.09 MB / 25k × 100 short-value data, with RSS delta 23.72 MiB vs 65.51 MiB. The remaining measured cost is per-cell inference, numeric parsing, regex, and row retention, not raw file loading.

**Scope:**

- Reduce per-cell Python function calls and repeated string normalization where semantics allow (batch/typed loops, early exit, avoid duplicate numeric/date attempts, run regex only on candidate columns).
- Replace full CSV row tuples and JSON `json.dumps` duplicate keys with a normalized digest/representation that preserves exact duplicate counts.
- Avoid unnecessary per-column transposition and intermediate structures on the JSON path; stream or process records incrementally where possible.
- Combine checksum verification with the processing read where safe, without weakening verification.
- Preserve exact caps, finding codes, severities, descriptions, duplicate counts, verified checksum, and error codes.
- Keep all domain interpretation and persistence in Python.

**Guardrails:** No change to the 20 MB / 25k-row / 100-column / 25-numeric-column / 250-finding caps without separate approval. No change to authorization or storage. Exact-equivalence tests are mandatory.

**Success gate:** On the same synthetic and a representative real corpus, median inspection time improves by at least 40% and traced peak memory by at least 40%, with zero finding-semantics differences. If not, proceed to D-07 benchmark.

**Why first:** Highest measured benefit, lowest integration cost, no new dependency, no deployment change.

### D-02: Add dependency-free measurement before optimizing further

**Decision:** Adopt lightweight measurement using the standard library and existing infrastructure.

**Scope:**

- Time request and worker entry points with `time.perf_counter` and structured logs.
- Count ORM queries with `CaptureQueriesContext` in tests and a debug-only middleware if needed.
- Record artifact size/rows/columns, inspection duration, peak RSS from the OS, queue wait, retry count, and cache hit/miss.
- Use PostgreSQL `EXPLAIN (ANALYZE, BUFFERS)` and `pg_stat_statements` where available.
- Do not add a metrics/tracing dependency in this step.

**Guardrails:** Do not log artifact contents, secrets, tokens, or personal data. Avoid per-row logging. Keep sampling bounded.

**Success gate:** A documented baseline exists for upload, analytics, admin dashboard, policy evaluation, and inspection at 25 and 100 columns.

**Why:** Without a baseline, no optimization can be verified and no library can be fairly compared.

### D-03: Tune PostgreSQL queries and indexes before adding a store

**Decision:** Adopt query-plan-driven tuning.

**Scope:**

- Capture top queries by total time and frequency.
- Add missing composite/partial indexes only where plans show sequential scans or expensive sorts on large tables.
- Remove avoidable `count()` loops, correlated per-row queries, and duplicate aggregate queries where a single grouped query is equivalent.
- Consider a short-TTL cache or a rebuildable PostgreSQL read model only after query tuning.

**Guardrails:** Migrations require approval and must be reversible. No denormalization that makes PostgreSQL non-authoritative. No analytics index that leaks tenant data or changes authorization.

**Success gate:** Top analytics/dashboard/lineage queries meet an agreed p95 target on representative data; no query regression in tests.

### D-04: Enable a short analytics cache only when repeated work is proven

**Decision:** Benchmark then adopt a bounded TTL for repeated aggregate loads.

**Scope:** Use the existing `cached_report` helper and `SDIX_ANALYTICS_CACHE_SECONDS`; default remains `0` until measured. Candidate TTL: 30-60 s. Cache key must include organization, purpose, period, and granularity; never cache raw rows or cross-tenant data. Response already exposes `cache_hit` and `cache_seconds`.

**Guardrails:** Authorization runs before cache lookup. No cache used for access decisions. TTL capped at 3600 s by settings.

**Success gate:** Repeated dashboard loads show a measurable DB-time reduction with acceptable freshness; no stale authorization or cross-tenant leakage.

### D-05: Keep Celery/Redis; tune routing and concurrency only after measurement

**Decision:** Adopt configuration-level queue improvements if queue metrics show starvation.

**Scope:** Measure queue depth and wait for `inspections` and `scanning`. If maintenance tasks delay inspections, route dispatch/recovery/reconciliation to a separate low-priority queue or a dedicated worker. Increase concurrency only after measuring per-artifact RSS.

**Guardrails:** No new broker. Preserve `acks_late`, prefetch 1, hard/soft limits, and idempotent lease fencing. Do not let maintenance tasks starve scans or inspections.

**Success gate:** Queue wait p95 within an agreed target; no increase in duplicate work or memory exhaustion.

### D-06: Keep server-rendered admin UI; improve only measured pages

**Decision:** Adopt small server-rendered improvements; reject SPA/chart frameworks.

**Scope:** Pagination, accessible tables, CSS-only charts, response size reduction. No JS build pipeline. No external CDN.

**Guardrails:** CSP/escaping, accessibility, no client-side authorization.

**Success gate:** Admin page p95 meets target; no new frontend runtime.

### D-07: Benchmark Polars only after D-01

**Decision:** Benchmark, then adopt only if the Python rewrite misses the gate.

**Scope:** A branch/prototype that parses and profiles a representative corpus with Polars behind an internal interface. Compare time, peak RSS, exact findings, caps, error codes, and behavior on malformed files. Verify cp312/cp314 Linux and Windows wheels. Run only in the inspection worker.

**Guardrails:** Native code isolated; no Polars in web requests; no business rules moved out of Python; fallback to the Python implementation; pin version and hash; fuzz malformed inputs.

**Success gate:** At least 30% additional improvement over the rewritten Python path at 100 columns, with exact equivalence and acceptable memory, or defer.

### D-08: Benchmark orjson only on JSON-heavy paths

**Decision:** Benchmark a narrow `orjson` adoption; do not adopt globally by default.

**Scope:** Duplicate-key canonicalization, upload JSON parse, audit/lineage metadata, or DRF rendering. Compare output equivalence and error behavior. The duplicate-key path should already be fixed by D-01, so the remaining use case may be small.

**Guardrails:** Pin version; verify wheels; preserve NaN/Infinity/default/UTF-8 semantics; no new service.

**Success gate:** At least 20% improvement on a measured JSON path without output changes, or defer.

### D-09: Defer DuckDB and materialized read models

**Decision:** Defer until live analytics is measured above target.

**Trigger:** Analytics p95 remains above an agreed threshold after D-03 and D-04, with evidence that query tuning and caching cannot close the gap.

**Preferred order:** PostgreSQL materialized view/read-model table first (same database, same authorization, rebuildable), DuckDB only if PostgreSQL cannot meet the need. Never make either authoritative; never use either for authorization; tenant-scope every query.

**Guardrails:** Rebuild job, freshness indicator, backfill, deletion/retention, encryption, access control, no raw PII duplication without approval.

### D-10: Defer native extensions; reject unsafe options

**Decision:** Defer PyO3/Rust; reject Cython and pybind11/C++.

**Trigger for PyO3:** A stable, narrow hot loop remains after D-01 and D-07, and a measured target cannot be met in Python or Polars.

**Guardrails:** Memory-safe Rust, no `unsafe` without review, isolated worker, wheel matrix, fuzzing, fallback, no web-path use.

**Why reject Cython/C++:** Higher maintenance and memory-safety risk for marginal expected gain; the team and codebase are Python-first.

### D-11: Reject microservices, Kafka, warehouses, and separate analytics databases

**Decision:** Reject for the current architecture.

**Rationale:** No measured bottleneck requires them; they add network boundaries, duplicate data, authorization drift, operational cost, and failure modes. PostgreSQL + Celery + Redis already cover transactional state, async work, and bounded analytics.

**Revisit only if:** measured volume/latency exceeds the monolith's capability by a wide margin and a rebuildable, tenant-safe design is approved.

### D-12: Keep PostgreSQL authoritative and analytics non-authoritative

**Decision:** Adopt as an invariant.

**Scope:** Any cache, read model, or future columnar store is derived and rebuildable. Authorization is evaluated in Django/domain services before data access. Analytics endpoints never grant access and never become the source of truth for policy.

### D-13: Pin the production web server/process model

**Decision:** Adopt documentation and deployment configuration for the web server.

**Scope:** Specify Gunicorn/WSGI workers, timeouts, keep-alive, max requests, and connection budget. The repository currently defines only the WSGI application. Uvicorn/ASGI is deferred; there is no demonstrated async need.

**Guardrails:** Align worker count with PostgreSQL connection limits and `conn_max_age=60`; measure connection pressure before adding PgBouncer.

### D-14: Choose one observability path, not two

**Decision:** Defer; when approved, choose either OpenTelemetry or Prometheus, not both.

**Preferred first step:** D-02 dependency-free baseline. If a full stack is approved, OpenTelemetry for traces + metrics via one collector is preferable to two separate SDKs. Define redaction and cardinality rules before instrumentation.

### D-15: Preserve exact finding and policy semantics

**Decision:** Adopt as an invariant for every optimization.

**Scope:** Any change to inspection, transformations, readiness, trust, or policy must pass exact-equivalence tests for codes, thresholds, counts, reasons, state transitions, checksums, and audit events. Performance is not a reason to weaken a cap or skip a verification.

## 4. Recommended future architecture

```
                         +---------------------------+
                         |  External TLS / web server|
                         |  (pinned, documented)     |
                         +-------------+-------------+
                                       |
                         +-------------v-------------+
                         |  Django 5.2 modular monolith |
                         |  - central authz in policy  |
                         |  - domain services          |
                         |  - DRF + server-rendered UI |
                         |  - optional short-TTL cache |
                         +---+--------+--------+-------+
                             |        |        |
                 +-----------+        |        +------------+
                 |                    |                     |
        +--------v--------+  +--------v--------+   +--------v---------+
        | PostgreSQL 16   |  | Redis 7         |   | Private storage  |
        | authoritative   |  | cache/throttle/ |   | local or S3      |
        | + read models   |  | broker          |   | tenant-scoped    |
        |   (rebuildable) |  | disposable      |   | server keys      |
        +-----------------+  +-----------------+   +------------------+
                             |
                 +-----------v----------------------------+
                 | Celery workers (same image)           |
                 | inspections: profile/transform/recover|
                 | scanning: ClamAV                      |
                 | beat: dispatch/recover/reconcile      |
                 | optional low-priority maintenance queue|
                 +---------------------------------------+
```

Characteristics:

- One language, one framework, one authoritative database, one cache/broker, one storage abstraction.
- Analytics remains live or uses rebuildable PostgreSQL read models; no warehouse by default.
- Native/columnar processing, if adopted, is confined to the inspection worker behind a Python interface.
- Observability is deliberate and redacted; no tenant identifiers as metric labels.
- Authorization remains centralized and is never delegated to a cache, analytics engine, or native library.

## 5. What would change these decisions

| Signal | Threshold | Consequence |
|---|---|---|
| Python inspection rewrite improves ≥40% time/memory | Gate D-01 | Stop; no native library needed |
| Python rewrite improves <40%, Polars ≥30% beyond it with equivalence | Gate D-07 | Adopt Polars in worker; keep fallback |
| Analytics p95 still above target after tuning + cache | Gate D-03/D-04 | Evaluate PostgreSQL read model, then DuckDB |
| Queue wait p95 above target with concurrency 1 | Gate D-05 | Split maintenance queue; raise concurrency within memory budget |
| DB connection waits/exhaustion | Connection metrics | Reduce `conn_max_age`/processes; consider PgBouncer |
| JSON path >20% of request CPU | Profiling | Benchmark orjson narrowly |
| Production incident diagnosis remains slow | Ops review | Approve one observability path |

## 6. Explicit approval requested

This assessment performed no implementation. Approval is requested for the following, in order:

1. **Phase A (no new dependencies):** implement D-01 Python inspection rewrite and D-02 dependency-free baseline instrumentation, with exact-equivalence tests and no settings/model/migration changes.
2. **Phase B (measured, small):** apply D-03 query/index tuning (migrations only if approved) and D-04 short-TTL analytics cache after baseline evidence.
3. **Phase C (new dependencies, separate approval):** benchmark D-07 Polars and D-08 orjson under a controlled local/staging environment.
4. **Phase D (architectural, separate approval):** PostgreSQL read model, observability stack, queue topology, or native extension only if the gates above are met.

No commit, push, merge, install, migration, or deployment change should occur before that approval.

## 7. Consequences and risks of the recommendation

- **Accepted risk:** the Python rewrite may not reach the 40% target. Mitigation: exact tests, incremental profiling, and a pre-approved Polars benchmark gate.
- **Accepted risk:** deferring DuckDB means large historical analytics may remain slower than a columnar warehouse. Mitigation: query tuning, caching, and PostgreSQL read models are cheaper and sufficient until measured otherwise.
- **Accepted risk:** deferring observability keeps diagnosis manual. Mitigation: dependency-free baseline first; approve a stack only with redaction/cardinality rules.
- **Rejected risk:** adopting native code or a new service before measurement would add attack surface and operational burden without evidence.
- **Overall:** the smallest solution is also the most consistent with SDIX's architecture. Fix the measured algorithm, measure the rest, and only then add technology.
