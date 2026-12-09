---
sessionId: session-261209-123513-1d9t
---

# Requirements

### Outcome
Produce the five requested architecture and investigation documents, grounded in existing SDIX records and controls. The documents will distinguish implemented capabilities, documented target design, known gaps, and recommendations that remain pending approval.

### Scope
- Cover analytics from intake, inspection/validation, dataset versions, storage/processing, readiness, evidence and Trust Passports, governance/access decisions, lineage, and authorized organizational usage. For each area, identify authoritative sources and mark unavailable or incomplete facts as gaps rather than inventing metrics.
- Specify metric definitions, source of truth, organization scope, calculation, reporting period, freshness, and calculation/schema versioning where appropriate; retain explicit empty and partial-data states.
- Evaluate C/C++ and `pybind11` against PostgreSQL, optimized Python, Polars, Apache Arrow/PyArrow, DuckDB, NumPy, and Rust-based processing/bindings. Do not claim native performance advantages or recommend native adoption without representative measured workloads.
- Preserve tenant isolation, existing authorization and purpose restrictions, classification, auditability, retention, privacy, and inference-risk controls; keep profiling distinct from validation, readiness, and trust decisions.
- Documentation only: no source changes, dependencies, migrations, native modules, analytics database, or infrastructure. The existing analytics API and mini-admin presentation are documented as current foundations; no frontend implementation is included.

# Technical Design

### Current Implementation
`backend/apps/analytics/views.py`, `tenancy.py`, `services.py`, `readiness.py`, `trust.py`, and `definitions.py` implement organization-scoped, bounded live PostgreSQL analytics with purpose filtering, freshness/empty/partial states, and metric definitions. `definitions.py` records source, formula, reporting period, and organization scope; runtime responses add reporting-period detail and freshness, but no calculation-version field is currently evident. `backend/apps/mini_admin/templates/mini_admin/organization_analytics.html` presents trends, tables, definitions, and empty states, while the browser view is in mini-admin. `docs/architecture/TRUST_INTELLIGENCE_ANALYTICS.md` has useful source/security guidance but stale statements that the organization API and view are absent.

Authoritative records include `intake.Artifact`, `inspection.InspectionRun`/`Finding`, immutable readiness assessments, evidence/claim assessments, lineage records, policy decisions, grant events, and audit events. `AuditEvent` is append-only and deliberately records allowlisted metadata; `ArtifactScanOutboxEvent` and `InspectionOutboxEvent` are workflow dispatch outboxes, not a complete analytics event contract. `backend/apps/inspection/inspectors.py` currently bounds CSV/JSON profiling to 20 MB, 25,000 rows, 100 columns, and 25 numeric columns. `requirements.txt` contains no analytics/native processing libraries; `docker-compose.yml` provides PostgreSQL-backed Celery workers, Redis, and Celery Beat.

### Key Decisions
- Assess a hybrid pipeline: retain live PostgreSQL aggregates for current, well-supported metrics; propose transactional, versioned domain outbox events for reliable event-time analytics; use idempotent Celery consumers to maintain organization-scoped PostgreSQL read models/snapshots. Treat this as a recommendation for approval, not an accepted implementation decision.
- Keep PostgreSQL authoritative and the initial analytics read model in PostgreSQL. Defer a separate analytical database or event bus until measured workload, freshness, and operations requirements justify it; do not amend accepted ADR-009 as part of this assessment.
- Consume stored authoritative outcomes rather than reproducing readiness, policy, trust, or lineage logic. Profile only authorized structured artifacts in isolated bounded workers; do not expose raw values or individual records in organization aggregates.
- Make native implementation conditional on representative workload benchmarks. If approved representative datasets, hardware, and workload evidence are unavailable, explicitly defer the performance decision rather than making an unsupported recommendation.

### Architecture Diagram
```mermaid
graph LR
D[Domain transaction] --> O[Versioned domain outbox]
O --> W[Idempotent Celery consumer]
W --> R[PostgreSQL read models]
D --> L[Live PostgreSQL aggregates]
L --> A[Authorized analytics API]
R --> A
W --> P[Isolated profiling worker]
P --> R
A --> F[Organization visualization]
```

### File Structure
Add the requested documents under `docs/architecture/`:
- `SDIX_FIRST_PARTY_ANALYTICS_ARCHITECTURE.md` — current/target components, event-to-read-model flow, API/visualization boundary, separation of transactional and analytical workload, and approval status.
- `SDIX_ANALYTICS_EVENT_MODEL.md` — source-domain coverage, event envelope/schema versioning, transaction/outbox reliability, deduplication, ordering, retries/replay, redaction, retention, and audit boundaries.
- `SDIX_ANALYTICS_METRIC_CATALOG.md` — metric definitions and evidence-backed source/status across all requested domains, including explicit unsupported or incomplete metrics.
- `SDIX_NATIVE_ANALYTICS_EVALUATION.md` — candidate comparison and a reproducible benchmark decision gate; no unsupported performance conclusions.
- `SDIX_DATASET_PROFILING_STRATEGY.md` — supported structured formats, bounded-memory processing, version comparisons, privacy protections, and separation from validation/trust.

Update `docs/architecture/TRUST_INTELLIGENCE_ANALYTICS.md` to reconcile implemented API/UI claims and cross-reference the assessment without duplicating its detailed content.

### Risks
- Existing state tables and selectively recorded audit events cannot reconstruct every historical transition; each proposed metric must disclose source coverage and event-time limitations.
- Reusing workflow outboxes as analytics events would couple separate contracts; the assessment will define domain facts, safe payloads, and idempotent delivery separately.
- Profiling distributions and lineage/usage aggregates can still disclose sensitive or inferable information; tenant scope, minimum-group/suppression review, and purpose restrictions must be evaluated before exposure.

# Testing

### Validation Approach
- Cross-check every stated current capability, source, permission, bound, and limitation against the named Django apps, API, templates, settings, and deployment configuration.
- Verify the metric catalog does not assert absent storage usage, event history, lineage/governance coverage, or profiling output; unavailable data is described as unavailable rather than shown as zero.
- Check that the event model preserves transactional source-of-truth ownership, tenant scoping, idempotency, privacy, and retention boundaries, and does not treat the current selective audit log or dispatch outboxes as comprehensive events.
- Check that native evaluation contains all requested candidate families and requires representative measurements before an adoption recommendation; no dependencies, benchmark harness, runtime code, or infrastructure are introduced.
- Review Markdown links, diagrams, requested filenames, and consistency with the existing architecture decision record. Runtime tests are out of scope because no application code is changed.

# Delivery Steps

### ✓ Step 1: Establish the analytics architecture assessment
The target architecture and current-state documentation are aligned without changing the accepted runtime design.
- Add `docs/architecture/SDIX_FIRST_PARTY_ANALYTICS_ARCHITECTURE.md` with the selected hybrid outbox proposal, live PostgreSQL baseline, source-of-truth boundaries, API/visualization separation, and approval status.
- Update `docs/architecture/TRUST_INTELLIGENCE_ANALYTICS.md` to correct stale implementation/gap statements and cross-reference the new assessment.
- Keep ADR-009 unchanged until the proposed architecture is explicitly approved.

### ✓ Step 2: Define reliable analytics events
The analytics event assessment specifies what can be captured reliably and how consumers remain recoverable.
- Add `docs/architecture/SDIX_ANALYTICS_EVENT_MODEL.md` mapping each requested event area to authoritative records and current coverage.
- Define a versioned, minimized event envelope and transactional source/outbox requirement, plus idempotent processing, retries, replay, retention, and failure visibility.
- Distinguish analytics events from the existing scan/inspection work-dispatch outboxes and selective audit records.

### ✓ Step 3: Catalog evidence-backed metrics
The metric catalog gives each supported metric a traceable contract and marks unsupported metrics explicitly.
- Add `docs/architecture/SDIX_ANALYTICS_METRIC_CATALOG.md` using `backend/apps/analytics/definitions.py` and domain models as the baseline.
- Record definition, authoritative source, organization scope, formula, period, freshness, and appropriate calculation/schema version for each metric.
- Cover intake, profiling/validation, versions, storage/processing, readiness, trust/evidence, governance/access, lineage, and authorized usage without asserting unavailable data.

### ✓ Step 4: Evaluate native computation options
The technology assessment compares candidates and defers native adoption unless real benchmark evidence supports it.
- Add `docs/architecture/SDIX_NATIVE_ANALYTICS_EVALUATION.md` comparing PostgreSQL, optimized Python, Polars, Arrow/PyArrow, DuckDB, NumPy, C/C++ with `pybind11`, and Rust processing/bindings across the requested workloads.
- Record current dependency and worker constraints from `requirements.txt` and `docker-compose.yml`, plus the operational and integration costs of native code.
- Specify representative workload, data, memory, throughput/latency, and correctness measurements; make no performance claim or native recommendation without those measurements.

### ✓ Step 5: Document safe dataset profiling
The profiling strategy describes safe automated profiling without conflating statistics with quality or trust decisions.
- Add `docs/architecture/SDIX_DATASET_PROFILING_STRATEGY.md` grounded in `backend/apps/inspection/inspectors.py` and its current parser limits.
- Define bounded-memory and safe large-file approaches, supported-format scope, schema/version comparison, and candidate statistics.
- Specify sensitive-value minimization, suppression/inference review, authorized isolated processing, and explicit separation from validation outcomes, readiness assessments, and Trust Passport decisions.