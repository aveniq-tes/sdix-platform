# SDIX Optimization Roadmap

Status: proposal for architectural approval. No work in this roadmap has been executed.
Date: 2026-12-09
Companion documents: `SDIX_PERFORMANCE_AUDIT.md`, `SDIX_TECHNOLOGY_DECISIONS.md`.

## 1. Roadmap principles

- Fix measured problems before adding technology.
- Keep Django/Python primary and PostgreSQL authoritative.
- Keep analytics non-authoritative and rebuildable.
- Isolate native code; never put it in the web request path.
- No microservices, duplicate infrastructure, or new stateful services without a measured gate.
- Every phase has an entry gate, exit criteria, and rollback.
- No phase starts without the prior phase's evidence.

## 2. Phase overview

| Phase | Theme | Dependency changes | Migrations | Status |
|---|---|---|---|---|
| 0 | Baseline and instrumentation | None | None | Proposed |
| 1 | Python inspection rewrite | None | None | Proposed |
| 2 | Query/write-path tuning | None | Only if approved | Proposed |
| 3 | Conditional caching and queue tuning | None | None | Proposed after Phase 0-2 |
| 4 | Dependency benchmarks (Polars, orjson) | New, separate approval | None | Conditional |
| 5 | Observability stack | New, separate approval | None | Conditional |
| 6 | Read model / native extension | New, separate approval | Possible | Conditional on gates |

## 3. Phase 0 — Baseline and instrumentation

**Goal:** Replace hypotheses with a reproducible baseline without adding dependencies.

**Duration:** 3-5 working days.

**Tasks:**

1. Define the measurement corpus:
   - 25-column and 100-column CSVs near 10-20 MB.
   - A numeric-heavy file, a text-heavy file, and a malformed file.
   - A JSON artifact near the 1 MB API cap and one near the artifact cap.
   - Optional: anonymized real artifacts, with approval and no PII retention.
2. Add dependency-free timing:
   - Request timing and status/route labels via middleware or web-server logs.
   - Worker task timing around `inspect_artifact`, scans, dispatch, recovery, and transformations.
   - DB query count via `CaptureQueriesContext` in tests; `EXPLAIN (ANALYZE, BUFFERS)` for top queries.
   - Queue depth/wait via Celery events or Redis inspection; no new library.
   - Peak RSS from the OS for worker processes.
3. Capture baselines for:
   - Upload (small, 5 MB, 20 MB).
   - Organization analytics (7/30/90/365-day ranges).
   - Readiness and trust analytics.
   - Mini-admin dashboard and analytics.
   - Lineage coverage.
   - Policy evaluation.
   - Inspection at 25 and 100 columns.
4. Store raw results and commands in `docs/performance/baselines/` (new folder; no code changes).
5. Document the hardware, Python version, PostgreSQL version, and storage backend used.

**Exit criteria:**

- A baseline table exists for at least the paths above.
- Query counts and top query plans are recorded.
- The measurement method is reproducible by another engineer.
- No new dependency, migration, or deployment change.

**Rollback:** Remove local scripts/logging; no production impact.

**Risks:** Measurement overhead, noisy laptop results, lack of representative data. Mitigation: repeat runs, report median/p90, and label synthetic vs real.

## 4. Phase 1 — Python inspection rewrite

**Goal:** Reduce measured CPU and memory without changing semantics.

**Duration:** 5-10 working days.

**Entry gate:** Phase 0 baseline exists. The current working tree already streams CSV and uses tuple-row dedupe; the target is the remaining per-cell cost, not raw file loading.

**Tasks:**

1. Refactor `inspect_artifact` to:
   - Reduce per-cell function calls via batched classification, early exit, and avoiding duplicate numeric/date attempts.
   - Run email/phone regexes only on plausible columns or sampled values where semantics allow.
   - Replace full CSV row tuples and JSON `json.dumps` duplicate keys with a normalized digest/representation that preserves exact counts.
   - Avoid unnecessary per-column transposition and intermediate structures on the JSON path.
   - Combine checksum verification with the processing read where safe.
   - Preserve row/column caps, numeric-column cap, finding cap, duplicate count, checksum, and error codes.
2. Add exact-equivalence tests comparing old and new outputs on:
   - CSV, JSON, TXT.
   - Empty files, one row, header-only, malformed rows, duplicate headers.
   - Unicode, NUL bytes, invalid UTF-8, very long cells.
   - 25/100 columns, numeric/text mixes, 25k-row boundary.
3. Benchmark before/after on the Phase 0 corpus; record time, p50/p90, peak RSS, and finding output hash.
4. Review for readability and keep the implementation Python-first.

**Exit criteria:**

- Median inspection time improves by ≥40% at 100 columns.
- Traced or RSS peak memory improves by ≥40% at 100 columns.
- All equivalence tests pass; no finding/error-code drift.
- No new dependency; no behavior change.

**Rollback:** Revert the inspection module; tests pin the old behavior.

**Risks:** Subtle numeric/date inference changes; duplicate normalization differences; memory regressions from new data structures. Mitigation: golden-output tests and staged benchmarking.

## 5. Phase 2 — Query and write-path tuning

**Goal:** Remove measured database waste before adding caches or stores.

**Duration:** 5-8 working days.

**Entry gate:** Phase 0 query baselines; Phase 1 not required to start read-only analysis, but code changes should follow it.

**Tasks:**

1. Tune top analytics/dashboard/lineage queries:
   - Replace per-node `count()` loops with grouped aggregates.
   - Batch latest-version lookups.
   - Remove duplicate aggregate queries where one grouped query is equivalent.
   - Add composite/partial indexes only where plans prove a need.
2. Throttle/sample API-key `last_used_at` writes (for example, update only if older than 5-15 minutes), preserving the operational signal.
3. Reduce duplicate full reads in transformations where safe; do not weaken checksum verification.
4. Evaluate `conn_max_age` and process/connection budget; document the result. Do not add PgBouncer unless connection metrics require it.
5. Add regression tests for query counts on critical endpoints.

**Exit criteria:**

- Top queries meet an agreed p95 target on representative data.
- API-key write rate is reduced without losing recent-use visibility.
- No N+1 or per-row query remains in analytics/lineage/admin paths.
- Migrations, if any, are approved, reversible, and tested.

**Rollback:** Revert migrations/code; indexes can be dropped.

**Risks:** Index bloat, write amplification from new indexes, plan regressions on different data distributions. Mitigation: `EXPLAIN` before/after, staging validation, and monitoring.

## 6. Phase 3 — Conditional caching and queue tuning

**Goal:** Absorb repeated load and protect worker latency without new infrastructure.

**Duration:** 3-5 working days.

**Entry gate:** Phase 0-2 show repeated identical queries or queue starvation.

**Tasks:**

1. Analytics cache:
   - Enable `SDIX_ANALYTICS_CACHE_SECONDS` at 30-60 s only for endpoints with acceptable freshness.
   - Verify tenant/purpose/period/granularity key scoping.
   - Add cache hit/miss logging.
2. Mini-admin dashboard:
   - Cache summary counts for 30-60 s if measured query-heavy.
   - Keep analytics report's existing 60 s cache; verify it is effective.
3. Celery:
   - Measure queue wait/depth.
   - If maintenance tasks delay inspections, route dispatch/recovery/reconciliation to a low-priority maintenance queue or worker.
   - Increase inspection concurrency only within measured memory headroom.
4. Document freshness expectations for analytics users.

**Exit criteria:**

- Repeated dashboard loads show a measurable DB-time reduction.
- Queue wait p95 meets target.
- No stale authorization, cross-tenant cache leakage, or duplicate-work increase.

**Rollback:** Set TTL to 0; revert routing/concurrency config.

**Risks:** Stale dashboards, cache key mistakes, memory exhaustion from higher concurrency. Mitigation: tenant-scoped keys, conservative TTL, memory-based concurrency cap.

## 7. Phase 4 — Dependency benchmarks (separate approval)

**Goal:** Decide whether a native library earns its cost.

**Duration:** 5-10 working days per candidate, timeboxed.

**Entry gate:** Phase 1-3 complete; a measured gap remains.

### 4a. Polars benchmark

- Prototype parsing/profiling for the Phase 0 corpus behind an internal interface.
- Compare time, peak RSS, exact findings, caps, and malformed-input behavior.
- Verify cp312/cp314 manylinux and Windows wheels.
- Run only in the inspection worker; keep a Python fallback.
- Adopt only if it beats the rewritten Python path by ≥30% with exact equivalence and acceptable memory/deployment cost.

### 4b. orjson benchmark

- Benchmark only JSON-heavy paths that remain material after Phase 1.
- Compare output/error semantics and wheel availability.
- Adopt only for a ≥20% measured gain on that path.

**Exit criteria:** A written benchmark report with reproducible commands, raw numbers, correctness results, and a go/no-go recommendation.

**Rollback:** Remove the dependency and interface switch.

**Risks:** Wheel unavailability on Python 3.14, semantic drift, native parser bugs, image size, threading behavior. Mitigation: pinned versions, fallback, fuzzing, Docker-only builds.

## 8. Phase 5 — Observability stack (separate approval)

**Goal:** Make production performance and failures visible.

**Duration:** 5-10 working days plus operations.

**Entry gate:** Phase 0 baseline shows manual diagnosis is insufficient; an observability backend is approved.

**Tasks:**

1. Choose one path: OpenTelemetry (traces + metrics) or Prometheus (metrics), not both.
2. Instrument Django, Celery, PostgreSQL, Redis, and storage at low sampling.
3. Define redaction: no tenant/user/dataset identifiers as metric labels; scrub URLs, tokens, and error bodies.
4. Protect the metrics endpoint or exporter.
5. Set alerts for queue wait, task failure rate, p95 latency, DB connections, and storage errors.
6. Document runbooks.

**Exit criteria:** Dashboards and alerts exist for the top paths; no PII/cardinality incident; overhead measured below an agreed threshold.

**Rollback:** Disable exporter/instrumentation; keep logs.

**Risks:** Cost, cardinality explosion, data leakage, collector failure. Mitigation: sampling, label budgets, redaction review, and collector isolation.

## 9. Phase 6 — Read models or native extensions (conditional)

**Goal:** Address a persistent limit that survived Phases 1-5.

**Entry gate:** Documented evidence that PostgreSQL tuning + caching cannot meet analytics targets, or that Python/Polars cannot meet inspection targets.

### 6a. PostgreSQL read model (preferred first)

- Rebuildable aggregate tables/materialized views.
- Refresh via Celery; expose freshness.
- Tenant-scoped; authorization remains in Django.
- Backfill, retention, and rebuild runbook.

### 6b. DuckDB (only if 6a is insufficient)

- Rebuildable columnar snapshots from PostgreSQL.
- Encrypted, permissioned files; no raw PII without approval.
- No ad hoc multi-tenant SQL; no access-control use.

### 6c. PyO3/Rust extension (last resort)

- One narrow, stable hot function.
- Memory-safe Rust, no `unsafe` without review.
- Wheel matrix, fuzzing, fallback, worker-only.

**Exit criteria:** Measured improvement over the best current path, correctness preserved, operational runbook, and security review.

**Rollback:** Switch back to PostgreSQL/Python path; keep the old implementation.

**Risks:** Data duplication, authorization drift, maintenance burden, native vulnerabilities. Mitigation: rebuildability, central authz, isolation, and review.

## 10. Work breakdown and sequencing

### Weeks 1-2

- Phase 0 corpus + measurement harness.
- Baseline report committed to `docs/performance/baselines/`.
- Phase 1 design and golden-output tests.

### Weeks 3-4

- Phase 1 implementation and benchmarks.
- Phase 2 read-only query analysis in parallel.
- Review gate: did the Python rewrite meet 40%?

### Weeks 5-6

- Phase 2 query/index/write fixes.
- Phase 3 cache/queue tuning if measurements support it.
- Regression and staging validation.

### Weeks 7-8

- Phase 4 timeboxed benchmarks (only if approved and only if a gap remains).
- Decision report: adopt/defer each candidate.
- Phase 5 observability approval package (if needed).

### Later

- Phase 6 only with a new architectural approval.

## 11. Metrics and targets

Targets are proposals to be confirmed after Phase 0. They are deliberately expressed as relative improvements and p95s, not invented absolute SLAs.

| Metric | Baseline source | Proposed target |
|---|---|---|
| Inspection time, 100 columns | Phase 0 | ≥40% improvement after Phase 1 |
| Inspection peak RSS, 100 columns | Phase 0 | ≥40% improvement after Phase 1 |
| Analytics p95, 90-day range | Phase 0 | Within agreed budget after Phase 2-3 |
| Admin dashboard p95 | Phase 0 | Within agreed budget after Phase 2-3 |
| Query count per critical request | Phase 0 | No unexplained growth; remove N+1 |
| API-key writes per request | Phase 0 | Update at most once per 5-15 min per key |
| Queue wait p95 | Phase 0 | Within agreed budget after Phase 3 |
| Task failure/retry rate | Phase 0 | No increase from optimization |
| Cache hit rate (if enabled) | Phase 3 | Measured and documented; no stale authz |
| Finding equivalence | Phase 1 tests | 100% identical outputs |

## 12. Non-goals

- No microservices.
- No Kafka, RabbitMQ, or a second broker.
- No warehouse or separate analytics database by default.
- No SPA or JS build pipeline for admin pages.
- No replacement of PostgreSQL as the authoritative store.
- No native code in the web request path.
- No change to central authorization or tenant isolation.
- No weakening of caps, checksums, or audit guarantees for performance.

## 13. Approval and stop point

This roadmap is a recommendation. The assessment stops here.

Before any implementation, approval is required for:

1. Phase 0 and Phase 1 (no new dependencies, no migrations).
2. Phase 2 migrations/indexes, if any.
3. Phase 3 cache/queue configuration changes.
4. Any Phase 4+ dependency, service, or data store.

No commit, push, merge, install, migration, or deployment change has been made. Git status and the final architecture/performance summary should be reviewed before proceeding.
