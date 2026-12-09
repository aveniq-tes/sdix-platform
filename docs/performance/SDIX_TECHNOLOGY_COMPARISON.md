# SDIX Technology Comparison

Status: assessment only. No candidate was installed or benchmarked.
Purpose: compare technologies against actual SDIX problems, not against general popularity.

## 1. Evaluation criteria

Every candidate is assessed on:

1. **Problem fit** — does it address an observed or measured SDIX problem?
2. **Integration cost** — how much code, testing, and deployment change is required?
3. **Correctness risk** — can it change finding semantics, authorization, or tenant isolation?
4. **Performance and memory** — expected effect, with measured evidence where available.
5. **Security** — native attack surface, data leakage, supply chain, isolation.
6. **Maintenance and TCO** — dependency count, upgrades, build complexity, operator burden.
7. **Platform compatibility** — Windows developer machines, Docker `python:3.14-slim`, Linux deployment, Python 3.12 CI.
8. **Principle alignment** — Django/Python primary, PostgreSQL authoritative, central authorization, rebuildable read models, no microservices or duplicate infrastructure.

Decision vocabulary:

- **Adopt** — implement in the current stack; no new runtime or service.
- **Benchmark** — run a controlled, approved comparison before deciding.
- **Defer** — plausible later, but not justified by current evidence.
- **Reject** — incompatible with requirements or principles; do not pursue.

## 2. Current baseline

| Capability | Current implementation | Strength | Weakness |
|---|---|---|---|
| HTTP/API | Django 5.2 + DRF 3.16 | Mature, one framework, centralized auth | Request overhead; no async data path |
| ORM/DB | Django ORM + PostgreSQL 16 + psycopg 3 | Authoritative, transactional, indexed | Live aggregates; no pooler |
| Cache | Redis (optional) | Already operated; shared throttles | Cache off for analytics by default |
| Background | Celery + Redis | Durable outbox/lease patterns | concurrency=1; shared inspections queue |
| CSV/JSON processing | stdlib `csv`/`json` | Zero dependencies, predictable | Per-cell Python loops; row retention; JSON full materialization |
| Hashing | stdlib `hashlib`/`hmac` | Correct, fast enough | Full extra passes across stages |
| Storage | local or S3 via django-storages | Private, tenant-scoped keys | Double transfer on upload |
| Admin UI | Django templates + Unfold | No JS build; accessible | Large server-rendered pages |
| Observability | logs only | Simple | No metrics/traces/query counts |

## 3. Candidate profiles

### 3.1 orjson

**Problem:** Python `json` is used for upload JSON pre-parse, the JSON-artifact duplicate-row path, audit metadata, and API rendering. CSV duplicate detection now uses tuples, so the measured CSV hot path has no `json.dumps` cost. The remaining JSON uses are bounded or peripheral.

**Component:** `backend/apps/inspection/inspectors.py` (JSON artifacts only), `backend/apps/intake/validation.py`, audit/lineage metadata, DRF rendering.

**Existing alternative:** stdlib `json`; DRF's JSON renderer.

**Integration:** Replace selected `json.dumps`/`json.loads` calls or configure a renderer. For JSON duplicate detection, a normalized digest is a better fix than a faster encoder. For upload JSON, the 1 MB cap makes the gain small. For API responses, a renderer-level change is broad and needs careful compatibility testing.

**Performance/memory:** Rust-based, generally faster and often lower allocation than stdlib for serialization/deserialization. Exact SDIX gain is unmeasured. It would not fix the dominant per-cell inference cost.

**Security:** Memory-safe Rust, widely used, no unsafe deserialization beyond JSON. Must pin version and verify wheels. It does not add a service or network surface.

**Maintenance:** One dependency, stable API, drop-in for most calls. Risk is subtle behavior differences (non-UTF-8, NaN/Infinity, `default=` handling) and serializer output formatting.

**Deployment:** Wheels for Linux and Windows; Python 3.14 support must be verified. No compiler needed if wheels exist.

**Compatibility:** High with Django/DRF; low risk if limited to internal canonicalization.

**Decision:** **Benchmark** — only after the inspection tuple/hash fix and only on JSON-heavy paths. Do not adopt globally on the strength of general benchmarks.

### 3.2 msgspec

**Problem:** Same JSON paths as orjson, plus potential typed decoding for OpenLineage/webhook payloads.

**Component:** JSON parsing/validation.

**Existing alternative:** stdlib `json` + DRF serializers; `openlineage-python` models.

**Integration:** Narrow use for JSON decode/encode; would duplicate some serializer/validation responsibility if used for request bodies.

**Performance/memory:** Fast, low-overhead typed decoding. The SDIX JSON bodies are small and bounded; the hot path is CSV cell processing, not JSON. Expected benefit is small.

**Security:** Memory-safe; strict typing can reduce malformed-payload risk. Adds another validation framework alongside DRF, which can fragment error semantics.

**Maintenance:** Additional dependency and a second serialization/validation style. TCO is higher than orjson for little SDIX-specific gain.

**Deployment:** Wheels for major platforms; verify 3.14.

**Compatibility:** Medium. It overlaps with DRF serializers and OpenLineage models.

**Decision:** **Defer** — revisit only if profiling shows JSON decode/encode above an agreed threshold. Prefer orjson for simple speed if that need ever appears.

### 3.3 Pydantic

**Problem:** None demonstrated. SDIX already uses DRF serializers and OpenLineage models for request validation.

**Component:** None needed.

**Existing alternative:** DRF serializers, Django forms, OpenLineage serializer.

**Integration:** Would introduce a parallel validation model layer and duplicate error handling.

**Performance/memory:** Pydantic v2 is fast for validation, but there is no measured SDIX validation bottleneck. It would add import time and memory.

**Security:** Mature, but a larger dependency surface. No security problem it solves here.

**Maintenance:** Two validation conventions, duplicate schemas, more upgrade surface.

**Deployment:** Wheels generally available; still another dependency.

**Compatibility:** Medium; not aligned with "smallest solution".

**Decision:** **Reject** — no demonstrated problem; DRF serializers are the correct boundary.

### 3.4 Polars

**Problem:** Measured inspection CPU/memory cost from per-cell Python inference, numeric parsing, regex checks, and row retention. Transformations use a similar in-memory CSV pipeline.

**Component:** `inspect_artifact` parsing/profiling; possibly transformation CSV operations.

**Existing alternative:** stdlib `csv` + Python loops + `statistics`.

**Integration:** Isolate behind an inspection backend interface. Polars would parse the CSV/JSON, compute column statistics, and return a normalized summary; Python would still apply caps, map findings, and persist. It must reproduce exact row counts, duplicate detection, type inference thresholds, error codes, and caps.

**Performance/memory:** Columnar, multi-threaded, Rust-based; likely large gains on wide files. Memory profile differs (Arrow buffers, possibly memory-mapped). Exact SDIX gain unmeasured. It may improve the 100-column case substantially, but only if configured to respect caps and avoid reading beyond them.

**Security:** Rust memory safety, but a large native dependency and supply chain. It parses untrusted files, so parser bugs are a real attack surface. Must run only in the isolated worker, never in the web request path, with the same byte/row/column caps applied before or during parsing.

**Maintenance:** Significant dependency, frequent releases, threading behavior, and semantics differences (null handling, type inference, CSV quoting). Requires a correctness harness and a fallback path.

**Deployment:** Wheels for Linux/Windows; Python 3.14 support must be verified. Image size grows. No compiler if wheels exist, but a fallback build path is needed.

**Compatibility:** Medium. Django remains primary; Polars is a library, not a service. It does not touch authorization or PostgreSQL.

**Decision:** **Benchmark** — after Python-level fixes, on a representative 20 MB / 100-column corpus, with exact-equivalence tests. If the Python rewrite already meets the target, defer Polars.

### 3.5 PyArrow

**Problem:** Columnar representation and efficient CSV/Parquet I/O for inspection or future read models.

**Component:** Inspection parsing, potential read-model files.

**Existing alternative:** stdlib `csv`; Polars would bring Arrow transitively.

**Integration:** Lower-level than Polars; more code to build profiling and duplicate detection. It is a strong foundation but not a turnkey profiler.

**Performance/memory:** Excellent columnar memory layout and zero-copy interchange; CSV parsing performance depends on the reader and threading. Memory can be higher for small files due to buffers.

**Security:** Mature C++/Rust components; native attack surface. Same isolation requirement as Polars.

**Maintenance:** Large dependency; version coupling with Polars/DuckDB if both are introduced.

**Deployment:** Wheels widely available; 3.14 verification required. Larger image.

**Compatibility:** Medium. Better as an internal representation than as a direct replacement for Python loops.

**Decision:** **Defer** — prefer Polars for a higher-level prototype. Revisit Arrow directly only if a read-model interchange format is justified.

### 3.6 DuckDB

**Problem:** Live analytics aggregate queries may become slow at large history; there is no precomputed read model.

**Component:** Analytics read models, not operational writes.

**Existing alternative:** Django ORM aggregates on PostgreSQL; optional Redis cache.

**Integration:** Build rebuildable columnar snapshots from PostgreSQL (or query PostgreSQL via extensions), then run analytical SQL. Authorization must stay in Django; the analytics store must never become an access-control path. It would add a new data store and ETL/rebuild process.

**Performance/memory:** Excellent for large scans and aggregations. At SDIX's current scale, PostgreSQL may already be sufficient, and DuckDB adds a second copy of data plus rebuild latency.

**Security:** Embedded, file-based; data duplication increases the privacy/tenant-isolation surface. Files must be encrypted/permissioned, and tenant scoping must be enforced before querying. Not suitable for multi-tenant ad hoc SQL without strict controls.

**Maintenance:** New artifact to build, validate, rebuild, monitor, and back up. Schema drift between PostgreSQL and DuckDB. TCO is materially higher than query tuning plus caching.

**Deployment:** Embedded library, no server, but needs persistent disk or object storage for snapshots. Wheels for major platforms; 3.14 verification required.

**Compatibility:** Medium. It does not replace PostgreSQL; it is a read-model engine. The principle "avoid duplicate infra" argues for deferring until measured need.

**Decision:** **Defer** — benchmark only if analytics p95 remains above target after query tuning and caching, and only with a rebuildable, tenant-scoped design.

### 3.7 NumPy

**Problem:** Vectorized numeric operations in inspection profiling.

**Component:** Numeric column statistics.

**Existing alternative:** Python `statistics` and loops.

**Integration:** Would require converting cells to arrays and handling mixed types; much of the cost is type inference, which NumPy does not solve by itself.

**Performance/memory:** Fast for homogeneous numeric arrays; overhead for small columns and object/string data. The inspection caps (25 numeric columns) limit the benefit.

**Security:** Mature, native but widely used; same isolation principle.

**Maintenance:** Moderate dependency; another array convention.

**Deployment:** Wheels widely available; 3.14 verification required.

**Compatibility:** Medium. Polars/Arrow would cover the same need more completely if columnar processing is adopted.

**Decision:** **Defer** — not the smallest solution; revisit only inside a columnar prototype.

### 3.8 Pandas

**Problem:** Would superficially fit tabular inspection/transformation.

**Component:** Inspection/transformations.

**Existing alternative:** stdlib `csv`; Polars/PyArrow if columnar processing is justified.

**Integration:** Large API surface, dtype semantics, and memory behavior. Reproducing exact SDIX findings and caps would be harder than with a focused Polars implementation.

**Performance/memory:** Convenient but memory-heavy; object dtype for strings can be worse than Python lists. It is not a reliable answer to the measured memory issue.

**Security:** Native dependencies; same isolation concerns.

**Maintenance:** Frequent releases and deprecations; a large dependency for a narrow need.

**Deployment:** Wheels available; image size grows.

**Compatibility:** Medium-low. Adds a second data-frame worldview alongside Django/ORM.

**Decision:** **Reject** — unnecessary dependency with worse memory characteristics for this workload.

### 3.9 PyO3 / maturin / Rust extension

**Problem:** If the Python inspection rewrite and Polars benchmark still leave a CPU bottleneck, a small Rust extension could implement the hot loop.

**Component:** A single pure function behind a Python interface, isolated in the worker.

**Existing alternative:** Pure Python; Polars if a library suffices.

**Integration:** Build a narrow extension for, for example, CSV cell classification or duplicate-key hashing. Keep caps, error mapping, and persistence in Python. Requires a build pipeline, wheel matrix, and ABI/version management.

**Performance/memory:** Rust can approach C speed with memory safety. Expected gain over a vectorized library is uncertain and may be small relative to I/O and Python orchestration.

**Security:** Memory-safe if no `unsafe`; supply chain and build reproducibility are the main risks. Must not run in the web process.

**Maintenance:** High. Rust toolchain, `maturin`, cp314 wheels, Windows/Linux builds, symbol/ABI issues, security updates. This is justified only for a stable, measured hot loop.

**Deployment:** `python:3.14-slim` has no Rust toolchain; CI would need a build job and wheel artifacts. Windows developers need Rust or Docker.

**Compatibility:** Medium-low. It violates "isolate native code" unless carefully contained.

**Decision:** **Defer** — last resort after Python and Polars benchmarks.

### 3.10 Cython

**Problem:** Accelerate Python loops without a new language runtime.

**Component:** Inspection hot loop.

**Existing alternative:** Pure Python; Polars.

**Integration:** Requires compiled modules, type annotations, and a build step. Debugging and profiling become harder.

**Performance/memory:** Can be fast, but gains depend on rewriting loops in a Cython-friendly style. Modern alternatives (Polars/Rust) offer better maintenance.

**Security:** Compiled native code; same isolation concerns.

**Maintenance:** Build matrix, ABI, limited contributor familiarity, harder reviews.

**Deployment:** Needs a compiler in CI/build; not in the slim runtime image.

**Compatibility:** Medium-low.

**Decision:** **Reject** — worse maintenance than Polars or a narrow Rust extension for this codebase.

### 3.11 pybind11 / C++ extension

**Problem:** Maximum control over a native hot loop.

**Component:** Inspection hot loop or parser.

**Existing alternative:** Pure Python; Polars; Rust.

**Integration:** C++ build, bindings, exception mapping, memory ownership, wheel matrix.

**Performance/memory:** Potentially fast; higher risk of memory-safety bugs when parsing untrusted files.

**Security:** C++ parser code handling untrusted input is the highest-risk option. Requires fuzzing, sanitizers, and isolation.

**Maintenance:** High. Toolchain, ABI, platform builds, security review.

**Deployment:** Compiler required; not in the current image.

**Compatibility:** Low.

**Decision:** **Reject** — unacceptable risk/TCO for the marginal expected gain.

### 3.12 Celery and Redis tuning

**Problem:** `inspections` queue carries long inspections plus maintenance tasks; concurrency is 1; no queue metrics.

**Component:** `backend/config/settings.py`, `docker-compose.yml`, task routing.

**Existing alternative:** Current Celery/Redis setup.

**Integration:** Add task timing/logging, measure queue depth, split maintenance tasks to a separate queue if needed, adjust concurrency after memory measurements. No new technology.

**Performance/memory:** Higher concurrency improves throughput but multiplies inspection memory (measured ~160-200 MB per large artifact). Must be bounded by container memory.

**Security:** No new surface; Redis must remain private and authenticated where supported.

**Maintenance:** Low; configuration and operational discipline.

**Deployment:** Compose changes only; production worker counts are deployment-specific.

**Compatibility:** High.

**Decision:** **Adopt** — measurement first, then minimal routing/concurrency changes. Do not add RabbitMQ/Kafka.

### 3.13 OpenTelemetry

**Problem:** No request/task/database/storage telemetry; performance regressions are invisible.

**Component:** Django middleware/instrumentation, Celery instrumentation, DB/storage spans.

**Existing alternative:** Logs only.

**Integration:** SDK + exporter + collector/backend. Requires dependency approval, configuration, sampling policy, and PII/cardinality review.

**Performance/memory:** Small per-request overhead if sampled and batched; collector adds infrastructure. Tracing every request can be costly at volume.

**Security:** Traces can leak tenant IDs, dataset IDs, URLs, and error details. Must define redaction and avoid high-cardinality labels. Exporter traffic must be authenticated.

**Maintenance:** New operational component and version lifecycle. Significant TCO relative to a small team.

**Deployment:** Collector/service or vendor endpoint. Works on Linux/Docker; Windows dev optional.

**Compatibility:** High with Django/Celery, but not the smallest first step.

**Decision:** **Benchmark/Defer** — start with dependency-free timing and query counts. Adopt OpenTelemetry only if a real observability backend is approved.

### 3.14 Prometheus client

**Problem:** No metrics for request latency, queue depth, task duration, cache hits, DB connections.

**Component:** Views/middleware/tasks; `/metrics` endpoint protected from public access.

**Existing alternative:** Logs.

**Integration:** `prometheus_client` + multiprocess mode for pre-fork workers, or a push gateway. Adds a dependency and a scrape endpoint. No Prometheus server exists in the repo.

**Performance/memory:** Low overhead per metric; cardinality is the main risk.

**Security:** Metrics can leak tenant names if labels are misused; endpoint must be network-restricted. No auth by default.

**Maintenance:** Moderate; metric naming, cardinality, multiprocess configuration.

**Deployment:** Needs a Prometheus-compatible backend or agent, which is new infrastructure.

**Compatibility:** High technically, but violates "avoid duplicate infra" until an observability stack is intentionally chosen.

**Decision:** **Defer** — choose one observability path (OpenTelemetry or Prometheus), not both, after baseline needs are defined.

### 3.15 Frontend tables/charts

**Problem:** Admin analytics pages are server-rendered; large templates may be heavy, but there is no measured client-side bottleneck.

**Component:** `mini_admin/templates`, admin analytics pages, CSS/JS.

**Existing alternative:** Django templates + Unfold + checked-in CSS/vanilla JS.

**Integration:** If needed, add accessible server-rendered tables, pagination, and lightweight CSS charts. Avoid a SPA or charting framework. No JS build pipeline exists.

**Performance/memory:** Server-rendered HTML is fast and cacheable; client-side frameworks add bundle, hydration, and API round trips. For 100-row admin tables, HTML is sufficient.

**Security:** Fewer dependencies and no CDN reduce supply-chain/CSP risk. Keep inline data escaped.

**Maintenance:** Low.

**Deployment:** No change.

**Compatibility:** High.

**Decision:** **Adopt (small)** — improve server-rendered tables/pagination and CSS only if a page is measured slow. **Reject** React/Vue/Next.js and heavyweight chart libraries for admin analytics.

### 3.16 Go/Rust/Java service

**Problem:** None demonstrated. Would be proposed for "performance" or "separation".

**Component:** Inspection, analytics, or policy as a separate service.

**Existing alternative:** Django app modules and Celery workers.

**Integration:** New service, API contract, auth, deployment, observability, data access, and failure modes.

**Performance/memory:** Could be faster for a narrow CPU task, but network/serialization and operational overhead usually dominate at this scale. No measured bottleneck requires it.

**Security:** New network boundary, auth mechanism, secrets, and attack surface. Duplicates authorization logic, risking drift.

**Maintenance:** High. Multiple languages, runtimes, deploys, and on-call surfaces.

**Deployment:** New containers/services, service discovery, health checks.

**Compatibility:** Low with the stated principles.

**Decision:** **Reject** — violates modular monolith, central authz, and smallest-solution constraints.

### 3.17 Kafka / warehouse / separate analytics database

**Problem:** Analytics may become slow; event volume may grow.

**Component:** Analytics/event pipeline.

**Existing alternative:** PostgreSQL + Celery outbox + Redis cache.

**Integration:** New broker/store, schema management, ETL, exactly-once/consistency design, operations.

**Performance/memory:** Scales analytics, but only if volume justifies it. At current scale, it adds latency and operational cost without evidence of need.

**Security:** Duplicates sensitive data, expands the tenant-isolation boundary, requires new access controls.

**Maintenance:** Very high TCO.

**Deployment:** Multiple new stateful services.

**Compatibility:** Low.

**Decision:** **Reject** for now; **Defer** only if measured analytics volume exceeds PostgreSQL capability by a wide margin and a rebuildable read-model design is approved.

### 3.18 PostgreSQL materialized views / read-model tables

**Problem:** Live analytics aggregates may be slow at large history.

**Component:** Analytics read models.

**Existing alternative:** Live ORM aggregates; optional Redis cache.

**Integration:** Add rebuildable aggregate tables or materialized views, refreshed by Celery. Keep tenant scoping and authorization in Django. Add migrations and refresh jobs.

**Performance/memory:** Large read gains for repeated aggregates; refresh cost and staleness trade-offs. PostgreSQL remains authoritative.

**Security:** Same database, same access controls; lower risk than a second store. Must not become an authorization source.

**Maintenance:** Moderate; refresh scheduling, staleness indicators, backfill.

**Deployment:** No new service.

**Compatibility:** High.

**Decision:** **Benchmark/Defer** — a PostgreSQL read model is the preferred first step if live analytics is proven slow, before DuckDB or a warehouse.

### 3.19 PgBouncer / connection pooler

**Problem:** Per-process `conn_max_age=60` can exhaust PostgreSQL connections under scale-out.

**Component:** Deployment layer.

**Existing alternative:** Reduce processes/`conn_max_age`; rely on PostgreSQL limits.

**Integration:** Add a pooler in front of PostgreSQL; configure Django to connect through it. Transaction pooling requires care with session-level features and advisory locks.

**Performance/memory:** Reduces connection overhead and protects PostgreSQL. Adds a network hop and a new operational component.

**Security:** Pooler must enforce TLS/auth; avoid shared credentials.

**Maintenance:** Moderate; another stateful service.

**Deployment:** New service or managed provider feature.

**Compatibility:** High if transaction pooling is compatible with the app's lock usage (must verify).

**Decision:** **Defer** — measure connection pressure first; prefer reducing `conn_max_age`/process count if sufficient.

### 3.20 Gunicorn/Uvicorn

**Problem:** Web server/process model is external and unspecified in the repository.

**Component:** Deployment.

**Existing alternative:** Provider-supplied WSGI server.

**Integration:** Document and pin the web server, workers, timeouts, and keep-alive. No application change.

**Performance/memory:** Worker count and timeout tuning can matter more than many code changes. Uvicorn would require an ASGI server and careful sync-ORM behavior; the app is WSGI-oriented.

**Security:** Standard server hardening.

**Maintenance:** Low.

**Deployment:** Deployment-specific.

**Compatibility:** High for Gunicorn; Uvicorn only if async is actually adopted.

**Decision:** **Adopt (documentation/config)** — pin the production server and process model. **Defer** ASGI migration; no demonstrated need.

## 4. Comparison summary

| Candidate | SDIX problem | Expected gain | Cost/risk | Compatibility | Decision |
|---|---|---|---|---|---|
| Python inspection rewrite | Measured CPU/memory | High | Low | High | **Adopt** |
| Query/index tuning | Live analytics/DB | Medium-High | Low | High | **Adopt** |
| Dependency-free telemetry | No baseline | High (enabling) | Low | High | **Adopt** |
| Short-TTL analytics cache | Repeated aggregates | Medium | Low | High | **Benchmark/Adopt** |
| PostgreSQL read model | Large-history analytics | Medium | Medium | High | **Defer** |
| orjson | JSON paths | Low-Medium | Low | High | **Benchmark** |
| msgspec | JSON decode/validate | Low | Medium | Medium | **Defer** |
| Polars | Inspection/transformations | High (hypothesis) | Medium | Medium | **Benchmark** |
| PyArrow | Columnar interchange | Medium | Medium | Medium | **Defer** |
| DuckDB | Analytics read models | Medium (unproven) | High | Medium | **Defer** |
| NumPy | Numeric profiling | Low-Medium | Low-Medium | Medium | **Defer** |
| Pydantic | Request validation | None (duplicates DRF) | Medium | Medium | **Reject** |
| Pandas | Tabular convenience | Low | High | Medium | **Reject** |
| PyO3/Rust | Residual CPU loop | Medium (unproven) | High | Medium-Low | **Defer** |
| Cython | Residual CPU loop | Medium | High | Medium-Low | **Reject** |
| pybind11/C++ | Residual CPU loop | Medium | Very high | Low | **Reject** |
| Celery/Redis tuning | Queue latency | Medium | Low | High | **Adopt** |
| OpenTelemetry | No telemetry | High (enabling) | High | High | **Benchmark/Defer** |
| Prometheus client | No metrics | Medium | Medium | High | **Defer** |
| Server-rendered UI | Admin page weight | Low-Medium | Low | High | **Adopt (small)** |
| Go/Rust/Java service | None | Low | Very high | Low | **Reject** |
| Kafka/warehouse | None at current scale | Low | Very high | Low | **Reject** |
| PgBouncer | Connection pressure | Medium (unproven) | Medium | High | **Defer** |
| Gunicorn/Uvicorn | Unspecified server | Medium | Low | High | **Adopt (config)** |

## 5. Cross-cutting conclusions

### 5.1 Performance

- The measured inspection cost is the only proven performance problem. It should be fixed in Python first.
- No candidate has a measured SDIX benefit yet. Every library comparison must be run against SDIX workloads after the Python baseline, not against vendor benchmarks.
- The highest-leverage non-algorithmic change is measurement: you cannot tune what you do not observe.

### 5.2 Security and reliability

- Any native parser (Polars, Arrow, DuckDB, Rust/C++) handles untrusted files or tenant data and must be isolated in a worker, pinned, fuzzed, and covered by a fallback.
- Authorization stays in Django. No analytics engine, cache, or read model may decide access.
- Analytics caches must be tenant- and purpose-scoped. No raw records in cache.
- Observability must avoid tenant/user/dataset identifiers as metric labels and must redact URLs/errors.

### 5.3 TCO

- Adding one library is cheap only if it stays a library. Adding a service, collector, warehouse, or second database changes on-call, security review, backups, upgrades, and hiring.
- The current stack has one language, one database, one cache/broker, and one storage abstraction. Preserve that unless a measured limit demands otherwise.
- Native extensions have the worst maintenance profile per unit of gain for this codebase.

### 5.4 Platform compatibility

- Windows development is viable today because the stack is pure Python. Any native candidate must provide Windows wheels or be developed in Docker.
- `python:3.14-slim` has no compiler. Candidate wheels must support cp314 manylinux; otherwise the image needs a build stage, which increases attack surface and build time.
- CI is Python 3.12. Candidate libraries must support both 3.12 and 3.14 until CI is updated.
- S3-compatible storage behavior varies; any range/multipart optimization must be tested against the actual provider.

### 5.5 Cross-project interoperability

- **OpenLineage:** remains the external lineage contract. Any columnar/analytics candidate must consume or emit standard OpenLineage events through the existing app, not invent a private lineage format.
- **Arrow/Polars:** Arrow IPC/Parquet is a portable interchange format if a read model or worker-to-worker handoff is ever needed. It does not require replacing Django or PostgreSQL.
- **DuckDB:** reads Parquet/Arrow/CSV and can query PostgreSQL extracts; it is embeddable, but it creates a second data copy and a separate lifecycle.
- **orjson/msgspec:** API-level JSON compatibility is standard; differences in non-finite numbers, encoding, and error messages must be tested.
- **OpenTelemetry/Prometheus:** both have broad language support, but choosing both creates duplicate instrumentation and operational overhead. Pick one.
- **S3-compatible storage:** keep the existing django-storages abstraction; do not couple code to a provider-specific SDK beyond the configured backend.
- **Native extensions:** a PyO3/Cython/pybind11 module would be private to this repository and not reusable across projects unless separately packaged; that increases maintenance without cross-project benefit.

## 6. Recommendation

Proceed with the smallest solution:

1. Keep Django/Python and PostgreSQL.
2. Rewrite the inspection hot path in Python, with exact-equivalence tests.
3. Add dependency-free measurement and PostgreSQL query plans.
4. Apply small query/write fixes and optional caching where measured.
5. Benchmark orjson and Polars only if the Python fixes leave a measured gap.
6. Defer DuckDB, native extensions, and any new service until evidence demands them.
7. Reject Pandas, Cython, pybind11/C++, microservices, and duplicate analytics infrastructure.
