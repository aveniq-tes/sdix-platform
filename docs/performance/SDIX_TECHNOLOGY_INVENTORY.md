# SDIX Technology Inventory

Status: assessment only. No runtime, dependency, settings, model, migration, deployment, or code changes were made.
Assessment date: 2026-12-09
Repository: `sdix-platform`
Branch inspected: `feat/security-assurance-reliability` (working tree contains uncommitted security, mini-admin, analytics, and MFA work)

## 1. Purpose and method

This inventory records what SDIX actually runs, based on source inspection of the repository rather than documentation claims alone. Every row below is traceable to a file, a settings value, or a lock/requirements file. Documentation was used only to confirm intent after the code was read.

Evidence rules used throughout the performance assessment:

- **Observed**: directly visible in source, configuration, or dependency metadata.
- **Measured**: produced by a reproducible local command during this assessment.
- **Hypothesis**: plausible but not yet proven.
- **Missing evidence**: cannot be concluded without instrumentation, a dependency, or a production-like environment.

## 2. Executive summary

SDIX is a server-rendered Django 5.2 monolith backed by PostgreSQL, with Redis used both as cache and as the Celery broker/result backend. Uploaded artifacts are stored in private local or S3-compatible storage and processed asynchronously by two Celery queues: `inspections` and `scanning`. The frontend is Django templates plus the Unfold admin theme and checked-in CSS/JS assets; there is no JavaScript application build pipeline.

The runtime is almost pure Python standard library for data handling. The only non-Django data-path dependencies are `psycopg`, `celery`, `redis`, `django-storages`/boto3, `cryptography`, `requests`, and `openlineage-python`. There is no Polars, PyArrow, DuckDB, NumPy, Pandas, orjson, msgspec, Pydantic, OpenTelemetry, Prometheus client, or native extension in the application.

The most important measured fact: the inspection path is both CPU- and memory-heavy. A synthetic 14.87 MB, 20,000-row, 100-column CSV took **11.7-12.7 seconds** of wall time and **199.6 MB** of traced peak Python memory in a warm local profile. The CSV reader already streams through a spooled temporary file and hashes while reading, but profiling still calls Python inference, numeric parsing, and regular expressions for every cell, and duplicate detection retains every row tuple. The upload path also hashes the artifact before the worker verifies it again. This is the clearest optimization target.

## 3. Runtime and platform

| Item | Value | Evidence | Notes |
|---|---|---|---|
| Runtime image | `python:3.14-slim` | `backend/Dockerfile` | Debian slim, no compiler toolchain beyond base image |
| Local interpreter | Python 3.14.7 in `.venv` | `\.venv\Scripts\python.exe` | Used for controlled profiling |
| CI interpreter | Python 3.12 | `.github/workflows/django-ci.yml` | Runtime is 3.14, CI is 3.12: version skew risk |
| Web server | WSGI application object | `backend/config/wsgi.py` | No Gunicorn/Uvicorn in `requirements.txt`; deployment supplies the server |
| ASGI | ASGI application object exists | `backend/config/asgi.py` | Not used by compose; no async server dependency |
| Database | PostgreSQL via `DATABASE_URL` | `backend/config/settings.py:342-372` | SQLite fallback only when no URL is set |
| DB driver | `psycopg[binary]==3.2.12` | `requirements.txt` | Binary wheel; no libpq build step |
| DB connection reuse | `conn_max_age=60`, health checks | `backend/config/settings.py:358-365` | Per-process pooling; no external pooler |
| Cache | Redis when `REDIS_URL` set, else local memory | `backend/config/settings.py:517-532` | Production validation requires Redis |
| Broker/result | Redis DB 1 / DB 2 | `backend/config/settings.py:575-576` | Cache uses DB 0 |
| Object storage | local private root or S3-compatible | `backend/config/settings.py:396-454` | `django-storages[s3]==1.14.6`; RustFS in CI |
| Malware scanning | ClamAV over TCP | settings `SDIX_CLAMAV_*`; `docker-compose.yml` | `clamav/clamav:stable`; no Python client library |
| Reverse proxy / TLS | external, not in repository | `docs/deployment/production-security.md` | App enforces redirects/HSTS when configured |

## 4. Application dependencies

Direct runtime dependencies from `requirements.txt`:

| Dependency | Version | Used for | Performance relevance |
|---|---|---|---|
| Django | 5.2.8 | HTTP, ORM, templates, admin | Primary framework; stays |
| django-unfold | 0.112.0 | Admin theme and dashboard | Templates and static assets only |
| djangorestframework | 3.16.1 | JSON API, auth, throttles, pagination | Request overhead, serializer cost |
| python-dotenv | 1.1.1 | `.env` loading | Startup only |
| openlineage-python | 1.55.0 | OpenLineage event model/client | Event validation, no hot loop |
| dj-database-url | 2.3.0 | DB URL parsing | Startup only |
| psycopg[binary] | 3.2.12 | PostgreSQL driver | DB round trips |
| redis | >=5,<7 | Django cache backend and Celery transport | Network round trips, throttle state |
| celery[redis] | >=5.5,<6 | Background tasks | Queue latency, worker concurrency |
| django-storages[s3] | 1.14.6 | S3-compatible storage | Upload/read bandwidth and latency |
| requests | 2.34.2 | Google OAuth token/userinfo calls | Admin login only |
| cryptography | 50.0.2 | MFA secret encryption | Admin login only |

Transitive dependencies of note: boto3/botocore (via django-storages), `kombu`, `billiard`, `vine`, `amqp` (via Celery), `sqlparse` (via Django), `certifi`, `urllib3`, `charset-normalizer` (via requests).

Not present anywhere in first-party imports (verified by search):

- Polars, PyArrow/Arrow, DuckDB, NumPy, Pandas
- orjson, msgspec, Pydantic
- OpenTelemetry SDK, Prometheus client, `django-prometheus`
- PyO3/maturin, pybind11, Cython, cffi, C extensions authored in this repository
- Kafka/Redpanda, RabbitMQ, Elasticsearch/OpenSearch, ClickHouse, Snowflake, BigQuery
- React/Vue/Svelte/Next.js or a frontend bundler

## 5. First-party application inventory

Approximate size (Python files and lines, excluding `__pycache__`):

| App | Python files | Lines | Responsibility |
|---|---:|---:|---|
| analytics | 14 | 3,809 | Live intake/readiness/trust aggregate read models and endpoints |
| audit | 14 | 299 | Append-only audit events, tenant audit API, PostgreSQL triggers |
| authn | 15 | 355 | Hashed scoped API keys, authentication, throttling |
| datasets | 10 | 445 | Organizations' datasets and immutable versions |
| evidence | 10 | 644 | Claims, evidence items, assessments, links |
| inspection | 19 | 1,503 | Bounded CSV/JSON/TXT inspection, findings, leases |
| intake | 35 | 4,304 | Quarantine upload, storage reservation, scan outbox, reconciliation |
| lineage | 11 | 771 | OpenLineage ingestion, mapping, coverage reporting |
| mini_admin | 36 | 5,545 | Separate admin surface, MFA, dashboard analytics |
| organizations | 10 | 185 | Organizations and memberships |
| passport | 10 | 446 | Trust Passport snapshots |
| policy | 22 | 3,404 | Grants, approvals, decisions, simulations, scope locks |
| projects | 9 | 705 | Research projects, dataset links |
| readiness | 11 | 557 | Purpose-specific readiness assessments |
| research_activity | 15 | 1,087 | Research activity records |
| research_execution | 15 | 1,463 | Execution environments, attempts, leases, authorization re-check |
| transformations | 15 | 3,439 | CSV transformation proposals, executions, output verification |
| **Total** | **289** | **30,462** | 45 models, 44 migration files, 102 URL declarations, 508 test methods |

Counts are repository facts, not performance claims. Templates: 26 HTML files under `backend/apps/mini_admin/templates` plus admin templates; checked-in CSS/JS assets exist under `backend/apps/mini_admin/static` and admin template dirs. `package.json` contains only `@neon/config`/`@neon/env`, so there is no JS build step to optimize.

## 6. Persistence inventory

Authoritative data lives in PostgreSQL. The main aggregates are:

- Organizations, memberships, users.
- Datasets and immutable dataset versions.
- Research projects and project-dataset links.
- Intake artifacts, scan outbox events, upload reservations, scan records.
- Inspection runs, findings, findings metadata, leases.
- Evidence claims, evidence items, claim assessments, links.
- Policy grants, approvals, decisions, simulations, change records.
- Readiness assessments.
- Trust Passport snapshots.
- Lineage events, dataset nodes, event-dataset observations, mapping history.
- Transformation proposals, executions, outbox events, verification records.
- Audit events and mini-admin audit logs.

Indexes and constraints observed (selected, not exhaustive):

- `datasets`: `(organization, status)`, `(organization, created_at)`; unique `(dataset, version_number)`.
- `inspection`: `(organization, created_at)`, `(state, created_at)`, `(run, severity)`; uniqueness around findings.
- `intake`: artifact ordering/indexes on creation; outbox indexes; reservation constraints.
- `evidence`: `(organization, created_at)` for claims and evidence; unique claim/evidence/relation.
- `audit`: `created_at` indexed, `(organization, created_at)`, `(target_type, target_id)`.
- `policy`: grant scope `(organization, dataset, action, purpose)`; policy-change `(organization, created_at)`.
- `readiness`: `(organization, created_at)`, `(dataset_version, purpose, created_at)`.
- `lineage`: unique `(organization, event_hash)`, `(organization, run_id)`, `(organization, job_namespace, job_name)`, unique node `(organization, namespace, name)`.

This is a healthy baseline for tenant-scoped listing and most aggregate filters. There is no separate analytics store, warehouse, materialized view, or read-model table.

## 7. Request and background topology

### 7.1 HTTP path

`SecurityMiddleware` → `RequestBodyLimitMiddleware` → session → common → CSRF → authentication → Django admin security → mini-admin auth → messages → clickjacking. Views then use the Django ORM or DRF serializers. JSON bodies use `BoundedJSONParser`; all JSON request bodies are capped at 1 MB by default; total request bodies are capped at upload size + 1 MB.

### 7.2 Upload and scanning path

1. `DatasetUploadView` validates size, extension, format, and encoding.
2. `hash_upload` streams chunks once to compute SHA-256, with size and NUL-byte checks.
3. A durable `Artifact` row is committed first as a reservation, with a server-controlled storage key.
4. The object is written to private storage outside the reservation transaction.
5. A third phase transitions the artifact to `quarantined` and writes a scan outbox event.
6. Celery Beat dispatches the scan outbox every 15 seconds; the `scanning` worker calls ClamAV.
7. Clean artifacts become eligible for inspection; inspection runs on the `inspections` queue.

### 7.3 Inspection path

`inspect_artifact` checks the byte size limit, streams CSV bytes into a `SpooledTemporaryFile` while computing SHA-256 and validating UTF-8/width, then profiles columns and detects duplicate rows from a tuple set. JSON artifacts are still read fully into memory, parsed, transposed into column lists, and deduplicated with per-row `json.dumps`. Findings are persisted with `bulk_create`. Limits: 20 MB, 25,000 rows, 100 columns, 25 numeric profiled columns, 250 findings. CSV is unloaded from the temporary file after inspection; JSON memory scales with the parsed document.

### 7.4 Analytics path

The organization analytics endpoints validate membership/API-key scope, then run live aggregate queries against authoritative domain tables. A short optional cache exists but defaults to `0` seconds. The mini-admin analytics builds cross-tenant aggregates and caches for 60 seconds; it is protected by mini-admin session/MFA and permission checks.

### 7.5 Admin path

Django Admin uses Unfold. Mini-admin has a separate signed cookie, its own middleware, login lockout, optional Google OAuth, and TOTP/recovery-code MFA. Admin requests are not a data-processing hot path; they are counted separately from API and worker load.

## 8. Deployment and environment inventory

- `docker-compose.yml` defines `redis`, `clamav`, and three worker profiles (`celery-operations-worker`, `celery-scanning-worker`, `celery-beat`). It does not define a web process; the web server is expected outside this compose file.
- Workers run with `--concurrency=1`. The `inspections` queue also handles outbox dispatch, stale recovery, upload reservation recovery, orphan reconciliation, and transformations. The `scanning` queue handles only malware scans.
- Beat cadence: outbox dispatch every 15 s, stale recovery every 60 s, orphan reconciliation every 6 h, transformation storage reconciliation every 1 h.
- Celery: JSON serialization, `acks_late`, reject on worker lost, prefetch 1, soft limit 240 s, hard limit 300 s, results ignored.
- Private storage: local path under the repository by default, or S3-compatible with SSE (AES256 or KMS), path-style/virtual addressing, 5 s connect timeout, 60 s read timeout, standard retries.
- Security: production fails closed without a non-default secret, allowed hosts, Redis, PostgreSQL, and an MFA encryption key. HTTPS redirect is on by default outside debug.
- CI: Python 3.12, PostgreSQL 16, RustFS S3-compatible service, migrations, role restrictions, rollback/reapply check, full test suite, S3 integration test.

## 9. Compatibility notes

| Area | Current state | Compatibility implication |
|---|---|---|
| Windows dev | Local venv Python 3.14.7, local storage, SQLite fallback | Pure-Python today, so no native build issue. Any native candidate must ship Windows wheels or be developed inside Docker. |
| Docker dev | `python:3.14-slim`; workers compose profile | Native wheels must exist for manylinux and cp314. No compiler is installed in the image. |
| Linux deployment | PostgreSQL + Redis + private storage; web server external | Optimizations must not assume a single host or local disk for shared state. |
| Python 3.14 | Runtime image; local venv | New libraries must publish cp314 wheels; otherwise builds add a toolchain and fail in the current image. |
| Python 3.12 CI | CI test environment | A 3.14-only syntax/API would pass locally but fail CI; keep compatibility with 3.12 until CI is updated. |
| PostgreSQL 16 | CI and production target | `EXPLAIN`, partial/expression indexes, and `pg_stat_statements` are available if enabled by the operator. |
| Redis 7 | Compose and production | Cache, throttles, Celery broker/result share one Redis; memory policy and eviction are operational risks. |
| S3-compatible storage | AWS S3 or RustFS/MinIO-style endpoints | Range reads and multipart uploads vary by provider; any streaming/range optimization needs provider verification. |

## 10. Technology gaps and risks

1. **No production performance instrumentation.** There is an uncommitted local CSV inspection benchmark harness (`backend/apps/inspection/benchmark_csv.py`, plus `test_inspector_csv.py`), but no timing middleware, query-count logging, worker task timing, queue-depth metric, or storage-latency metric. Findings in this assessment are therefore code-derived plus controlled local CPU/memory profiles.
2. **No observability stack.** No OpenTelemetry, Prometheus, StatsD, or Sentry. Production diagnosis currently relies on logs and database/provider metrics.
3. **Runtime/CI version skew.** 3.14 runtime, 3.12 CI. This affects dependency wheel availability and language-feature safety.
4. **No dependency lock with hashes.** `requirements.txt` uses ranges for Redis/Celery and pins other packages. Reproducibility depends on pip resolution at build time.
5. **No web-server dependency or process model in the repository.** Concurrency, worker count, timeouts, and keep-alive are deployment decisions not captured here.
6. **No external connection pooler.** `conn_max_age=60` per process is the only pooling. Worker/web process growth can exhaust PostgreSQL connection limits.
7. **Analytics and admin dashboards are live aggregate queries.** This is deliberate and consistent with the rebuildable-read-model principle, but it means dashboard cost scales with authoritative table size and selected date range.
8. **The inspection hot path is pure Python and allocation-heavy.** CSV avoids loading the raw file into application memory, but per-cell inference and duplicate-row retention still consume substantial CPU and memory. This is the largest measured performance risk and the first candidate for change.

## 11. Inventory conclusion

The stack is intentionally small and aligned with the stated principles: Django/Python remains primary, PostgreSQL remains authoritative, Redis and Celery are already operated, and no duplicate analytics infrastructure exists. The assessment should therefore prioritize algorithmic and query-level improvements inside the current stack before considering any new runtime, database, or service. The candidate technologies that could later be justified are narrow: faster JSON serialization, columnar processing inside the isolated inspection worker, and observability. None should be adopted before the Python-level fixes and baseline measurements are in place.
