# Trust Intelligence & Analytics

Status: Phase 0 assessment complete; Phase 1 foundation, the Phase 2 intake/inspection MVP, and the Phase 3 readiness drill-down and Trust/Evidence analytics are implemented. Lineage and Governance analytics remain planned.

This document is the reviewed boundary for SDIX analytics. Analytics is operational intelligence over authoritative SDIX records. It is not a general BI tool, warehouse, notebook environment, marketplace, or a second source of business truth.

## 1. Phase 0 assessment

### 1.1 What already exists

| Capability | Current implementation | Analytics implication |
| --- | --- | --- |
| Intake | `apps.intake.Artifact` with immutable content metadata, explicit state transitions, scan outbox and lifecycle timestamps | Authoritative source for intake receipts, scan backlog, approvals, failures and recorded byte volume. |
| Inspection | `apps.inspection.InspectionRun`, `Finding`, `FindingReview`, inspection outbox | Authoritative source for inspection outcomes and finding severity. Findings are signals, not conclusions. |
| Readiness | `apps.readiness.services.assess_dataset_readiness()` and immutable `ReadinessAssessment` snapshots | Analytics must read stored outcomes and snapshot checks; it must never reimplement or simplify the rule engine. |
| Evidence / trust | `Claim`, `EvidenceItem`, `ClaimEvidenceLink`, append-only `ClaimAssessment` | Authoritative source for verified/reported status. Never promote unverified declarations to fact. |
| Lineage | `LineageEvent`, `LineageDatasetNode`, `LineageEventDataset`, `LineageMappingHistory`, `coverage.py` report | Authoritative source for recorded relationships. Analytics must not fabricate or infer unsupported edges. |
| Governance | `AccessGrant`, `GrantEvent`, append-only `PolicyDecision`, append-only `AuditEvent` | Authoritative source for policy outcomes, grant lifecycle and audit history. Audit is immutable. |
| Platform analytics | `apps.mini_admin.dashboard_analytics` (global counts, 60-second cache, manager-only page, Django Admin page) | Reusable chart conventions and date-bucket vocabulary, but it is platform-wide and not organization-scoped. Keep it as the platform-operator view. |
| Tenant boundary | `Organization`, active `Membership`, API keys bound to one organization | The only acceptable analytics scope. No frontend-only filtering and no cross-organization aggregation without explicit authorization. |
| API security | DRF session/API-key authentication, scoped `APIKeyScopePermission`, tenant-constrained querysets, bounded parsers, throttles | New analytics endpoints must reuse these controls rather than add a parallel authorization path. |

### 1.2 Gaps and limits

- Organization-scoped analytics APIs and the organization mini-admin analytics page are implemented for intake/inspection, stored readiness, and trust/evidence. Lineage and Governance analytics remain planned.
- There is no complete event-time history for all domain transitions. In particular, current artifact states do not provide per-transition timestamps, so historical state changes, scan duration, and time-to-approval cannot be reconstructed reliably.
- Analytics currently uses bounded live PostgreSQL aggregation; there are no analytics snapshots or read models. Historical snapshots and calculation-version metadata remain potential extensions, not current capabilities.
- Provider-level object-storage usage is not integrated; recorded artifact byte size is not a measure of provider storage consumption or processing cost.
- Current metric definitions include source, calculation, reporting period, and organization scope, and responses include freshness plus empty/partial states. A calculation-version field is not currently evident.
- Existing CSV/JSON inspection profiling has strict parser limits and is not a general-purpose large-file profiling service. See the [profiling strategy](SDIX_DATASET_PROFILING_STRATEGY.md) for the assessment boundary.

### 1.3 Duplication and correctness risks

1. **Do not re-run readiness rules in analytics.** Read `ReadinessAssessment.outcome` and `snapshot` as-of the recording time. A percentage without rule/evidence references is not acceptable.
2. **Do not recompute policy.** Read recorded `PolicyDecision` rows or grant lifecycle state. Analytics must not call `simulate_access()` and present the result as a decision.
3. **Do not create a second lineage graph.** Lineage metrics must use recorded `LineageEventDataset` relationships and the existing coverage calculation.
4. **Do not create parallel audit, evidence or tenant tables.** Audit stays append-only and is never edited by analytics.
5. **Do not infer event times.** Artifact state is current state; transitions do not store per-transition timestamps. Do not report scan duration or time-to-approval until transition history exists.
6. **Do not expose raw private data.** Aggregates may include counts, byte totals, formats and state labels. Do not return filenames, storage keys, checksums, source URIs, claim text or user PII.

### 1.4 Read-model strategy

Phase 1 and Phase 2 use **live, bounded PostgreSQL aggregation** over the existing tables. This deliberately avoids a new analytics database, warehouse, Kafka topic, or duplicated tables.

- Filter by organization through the authoritative ownership chain (for example `Artifact -> DatasetVersion -> Dataset -> Organization`).
- Use `values().annotate()` / `aggregate()` server-side; no per-row Python loops over unbounded querysets.
- Bound the reporting window to 366 days and cap report buckets.
- Keep caches disabled by default. When `SDIX_ANALYTICS_CACHE_SECONDS` is non-zero, cache only the aggregate body, key it by organization + purpose + filters, and report `cache_hit` and the cache window in `freshness`.
- Add a materialized view or snapshot only after measured query cost or a confirmed freshness requirement proves it necessary, and after explicit review. Any such read model must remain organization-scoped and rebuildable from authoritative records.

### 1.5 Security model

- **Tenant isolation:** API requests resolve exactly one organization. Session users need an active `Membership`. API keys are constrained to the key's organization and must carry `analytics.read` plus `datasets.read`, `inspection.read`, and `readiness.read` for the source domains represented by this aggregate.
- **Authorization:** server-side only. Returning `404` for an unauthorized organization avoids confirming its existence.
- **Purpose:** analytics requests declare a governed purpose from a closed allowlist. The purpose is recorded in the response; it never bypasses policy for dataset content.
- **Data minimization:** aggregate metadata only. No raw artifact content, private object keys, checksums, filenames, evidence text or user identifiers.
- **Query-cost controls:** bounded date range, bounded bucket count, aggregated SQL, organization filter first, and a dedicated `analytics` throttle scope.
- **Export:** no CSV/raw export in the first slice. Any future export requires an explicit authorization and audit decision.
- **Audit:** analytics reads do not mutate or delete audit records. A request-level audit trail is not added by default because it would create high-volume append-only noise; access control is enforced at the API boundary.

## 2. Domain roadmap

### Phase 1 — Analytics foundation (implemented)

- New `apps.analytics` app with no database models and no migrations.
- Closed purpose allowlist, validated date ranges, granularity contract and response envelope.
- Organization resolution for session users and API keys.
- `analytics.read` API-key scope, source-domain read scopes, and an `analytics` throttle.
- Metric-definition registry documenting definition, source of truth, calculation, reporting period, freshness and organization scope.
- Organization API endpoints: `GET /api/v1/organizations/{organization_id}/analytics/intake/`, `/readiness/`, and `/trust/`.
- Mini-admin manager page: `GET /<mini-admin-path>/organizations/<uuid>/analytics/`, presenting intake/inspection, readiness, and trust/evidence analytics.
- Tests for calculations, empty data, date filters, tenant isolation, authorization, purpose restrictions, invalid filters, query bounds, cache behavior, bucket behavior, frontend states and accessibility. PostgreSQL-backed verification completed against a disposable local Docker test database (23 analytics tests passing, including readiness outcome summaries and source-domain API-key scope enforcement).

### Phase 2 — Intake Analytics MVP (implemented)

Metrics, all organization-scoped:

| Metric | Source | Reporting period |
| --- | --- | --- |
| Artifacts received | `intake.Artifact.created_at` | Selected period |
| Artifact bytes received | `Artifact.byte_size` | Selected period |
| Artifacts scanner-cleared | Current `Artifact.state` for receipts in period | Selected period |
| Artifacts approved | Current `Artifact.state` for receipts in period | Selected period |
| Artifacts failed / rejected | Current `Artifact.state` for receipts in period | Selected period |
| Inspection runs / failures | `inspection.InspectionRun.created_at` and state | Selected period |
| Pending scan backlog | Current `Artifact.state` across the organization | Current snapshot |
| Awaiting human approval | Current `Artifact.state='clean'` across the organization | Current snapshot |
| Current failed artifacts | Current `Artifact.state='failed'` across the organization | Current snapshot |
| State, format and inspection-state distributions | Authoritative choice fields / `detected_format` | Selected period |
| Stored readiness outcome counts | `readiness.ReadinessAssessment`, filtered by organization and declared purpose | Selected period |
| Data-quality notes | Missing scanner metadata or missing completed-inspection timing | Selected period |

Explicit limitations:

- Artifact state is a current value, not an event history; failure/rejection counts are “receipts in the period whose current state is failed/rejected”.
- Byte totals use recorded `Artifact.byte_size`; provider-level object-storage usage is not integrated.
- Inspection findings are signals, not scientific or legal conclusions.
- Readiness outcome counts reuse immutable stored assessments only; they neither rerun checks nor grant or imply access.
- An empty result is a valid operational result, never a zero-filled fabricated trend.

### Phase 3 — Readiness drill-down and Trust/Evidence (implemented)

Readiness drill-down, all organization-scoped and filtered by the declared purpose:

- Latest stored assessment per dataset version within the selected period (bounded to 100 versions; truncation is reported in `partial`).
- Per-assessment `assessment_id`, dataset version number, outcome, action, engine version, profile version and stored snapshot checksum, plus a recomputed-integrity flag.
- Per-assessment counts for checks passed/failed and stored blocker, missing-evidence, human-review and condition codes.
- Frequency breakdowns of blocker, missing-evidence, human-review and condition codes across the latest assessments shown. These are stored rule-code frequencies, not a readiness score.
- Data-quality signals: snapshot-integrity gaps, incomplete engine/profile metadata, and assessments with no stored checksum.
- Metrics are read from immutable `ReadinessAssessment` outcomes and snapshots. Analytics does not re-run readiness rules and does not treat an outcome as an authorization grant.

Trust/Evidence, all organization-scoped:

- Claims created in the selected period, with current status taken from the latest append-only `ClaimAssessment`. `submitted` claims remain explicitly labelled unverified.
- Verified, corroborated, disputed, rejected, expired and superseded counts stay distinct.
- Evidence coverage: supporting / contradicting / context-only / no-evidence links, accepted-without-support, and accepted-with-contradiction.
- Category-by-status breakdown and evidence-kind, assessment-method and assessment-status distributions.
- Data-quality signal for evidence items with no stored checksum.
- Accepted-without-support and accepted-with-contradiction are reported as review signals, not as a trust score or a final conclusion. Claims and evidence are not filtered by the declared purpose; the purpose is a governance declaration only.

No inferred trust score. No percentage without the underlying rule/evidence references.

### Phase 4 — Lineage and Governance

- Reuse `lineage.coverage` calculations for mapped/unmapped nodes, observations and incomplete runs.
- Governance metrics from append-only `PolicyDecision`, `GrantEvent` and `AuditEvent`: allow/deny by action/purpose, grant lifecycle age, and audit volume. No mutation or reinterpretation of audit.
- Only then consider cross-domain organizational intelligence. Any cross-organization aggregation requires an explicit governed purpose, authorization model and review.

## 3. API contract

All three endpoints share the same query parameters, date-range validation, purpose allowlist, throttles and error contract:

| Endpoint | Required API-key scopes |
| --- | --- |
| `GET /api/v1/organizations/{organization_id}/analytics/intake/` | `analytics.read`, `datasets.read`, `inspection.read`, `readiness.read` |
| `GET /api/v1/organizations/{organization_id}/analytics/readiness/` | `analytics.read`, `datasets.read`, `inspection.read`, `readiness.read` |
| `GET /api/v1/organizations/{organization_id}/analytics/trust/` | `analytics.read`, `datasets.read`, `claims.read` |

Query parameters:

| Parameter | Required | Contract |
| --- | --- | --- |
| `start` | No | ISO date. Default: 30 days before `end`. |
| `end` | No | ISO date. Default: today. Cannot be in the future. |
| `granularity` | No | `day`, `week` or `month`. Default: `day`. |
| `purpose` | No | Allowlisted governed purpose. Default: `internal_quality_review`. |

Response envelope (stable keys):

```json
{
  "organization": {"id": "...", "name": "..."},
  "purpose": "internal_quality_review",
  "reporting_period": {"start": "2026-01-01", "end": "2026-01-31", "granularity": "day"},
  "freshness": {"generated_at": "...", "data_as_of": "...", "source": "live_postgresql_aggregation", "cache_hit": false, "cache_seconds": 0},
  "summary": {"artifacts_received": 0, "readiness_assessments": 0, "...": 0},
  "attention": {"pending_scan": 0, "awaiting_approval": 0, "failed": 0},
  "data_quality": {"artifacts_without_scanner_metadata": 0, "completed_inspections_without_timing": 0},
  "partial": {"is_partial": false, "notes": []},
  "empty_state": {"is_empty": true, "message": "..."},
  "daily": [],
  "chart_series": [],
  "breakdowns": {"artifact_states": {}, "artifact_formats": {}, "inspection_states": {}, "readiness_outcomes": {}},
  "metrics": [],
  "limitations": []
}
```

`metrics` entries carry `definition`, `source_of_truth`, `calculation`, `reporting_period`, `organization_scope` and the response freshness timestamp reference. `daily` is always the accessible tabular alternative to the charts.

Readiness response adds: `summary.readiness_assessments`, `summary.readiness_versions`, `summary.readiness_latest_assessments`, per-outcome counts, rule-code occurrence totals, `data_quality` integrity/metadata/checksum gaps, `breakdowns.outcomes` and rule-code frequency breakdowns, `latest_assessments` (bounded, latest per version), `latest_assessments_truncated`, `partial` truncation/integrity notes, `metrics` and `limitations`.

Trust response adds: `summary` claim-status and evidence counts, `coverage` (support/contradiction/context/no-evidence/accepted-without-support/accepted-with-contradiction), `claim_category_coverage`, `data_quality.evidence_items_missing_checksum`, `review_signals`, claim-status/evidence-kind/assessment-method/assessment-status breakdowns, `daily`/`chart_series`, `metrics` and `limitations`. A `partial` flag is reserved for incomplete data such as a missing checksum, while `review_signals` carries contradiction and missing-support warnings.

Error contract: invalid dates, ranges, granularity or purpose return `400` with field errors. Unauthorized or foreign organizations return `404` for session users and API keys. Missing API-key scope returns `403`. Unauthenticated requests return `401`.

## 4. Current implementation and proposed extension

Phases 1–3 have no analytics database models or migrations. The current implementation is in `backend/apps/analytics/`, with organization-scoped API views, metric definitions, bounded PostgreSQL aggregation, stored readiness/trust builders, and request controls. The organization presentation is in `backend/apps/mini_admin/`. Current source files and tests are the implementation reference; the target architecture is assessed separately.

The proposed hybrid event/outbox and PostgreSQL read-model extension is not accepted or implemented. It must not be read as a change to ADR-009, which continues to describe the accepted live-aggregation baseline. See [SDIX First-Party Analytics Architecture](SDIX_FIRST_PARTY_ANALYTICS_ARCHITECTURE.md) for the recommendation and approval boundary, with detailed companion assessments for [events](SDIX_ANALYTICS_EVENT_MODEL.md), [metrics](SDIX_ANALYTICS_METRIC_CATALOG.md), [native computation](SDIX_NATIVE_ANALYTICS_EVALUATION.md), and [profiling](SDIX_DATASET_PROFILING_STRATEGY.md).

## 5. Acceptance criteria

- All metrics are organization-scoped and derived from authoritative records.
- No new analytics database, warehouse, queue or duplicated business rules.
- Purpose, date range, granularity and page inputs are validated server-side.
- Session and API-key access enforce the same tenant boundary.
- Empty, partial, error and cached responses are explicit and accessible.
- Charts always have a titled metric, period, context, labels and a table alternative.
- Readiness drill-down reads stored outcomes and snapshots only; it never re-runs readiness rules and never grants access.
- Trust/Evidence keeps verified, corroborated, submitted, disputed, rejected, expired and superseded distinct, and reports review signals without an inferred trust score.
- PostgreSQL-backed tests must cover calculations, isolation, authz, filters, bounds, freshness, bucket behavior, readiness drill-down and trust/evidence coverage before PostgreSQL-specific validation is considered complete.
- Existing tests remain green.
