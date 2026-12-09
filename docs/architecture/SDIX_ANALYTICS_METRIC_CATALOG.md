# SDIX Analytics Metric Catalog Assessment

**Status:** Evidence-backed catalog of current organization analytics and proposed source-backed metrics. Proposed metrics are not implemented and must not be shown as production values until separately approved and measured.

## Shared metric contract

Current organization analytics is served by `backend/apps/analytics/` from live PostgreSQL aggregates. The current definitions in `definitions.py` provide each metric's ID, label, unit, definition, source, calculation, reporting period, and single-organization scope. The response adds the actual date range and a reference to its freshness. No calculation-version field is currently present in the registry or response.

| Contract property | Current behavior and catalog rule |
| --- | --- |
| Organization scope | Exactly one authorized organization. Intake/artifact ownership is resolved through `Artifact -> DatasetVersion -> Dataset -> Organization`; other records use their organization ownership or that of their parent record. Never combine tenants. |
| Reporting period | For selected-period metrics, query dates are inclusive (`start` through `end`); SQL bounds are local-time start-of-day through the day after `end` exclusive. Default is 30 days; maximum is 366 days. Granularity is `day`, `week`, or `month`, capped at 400 buckets. |
| Current snapshot | `pending_scan`, `awaiting_approval`, and `failed_now` are current state counts with `as_of` set to report generation time, not historical period totals. |
| Purpose | Intake/readiness queries apply the selected governed purpose to readiness records. Trust/evidence requires a valid declared purpose but its claim/evidence source queries are not purpose-filtered; purpose is response context only. Do not imply otherwise. |
| Freshness | Responses expose `freshness.generated_at`, `data_as_of`, `source=live_postgresql_aggregation`, `cache_hit`, and `cache_seconds`. Cache is disabled by default; if enabled, cached body may be up to the configured interval old (bounded to 3,600 seconds) and retains the original generation/data-as-of time. |
| Empty/partial | Empty results are explicitly marked with `empty_state`; partial notes identify recorded data gaps, bounded/truncated results, or integrity gaps. An empty metric must not be relabeled as unavailable, and a missing source must not be represented as a zero. |
| Calculation/schema version | Current metrics are not explicitly versioned. Existing domain outcomes may carry their own versions (for example readiness engine/profile, policy, passport schema), but those are not analytics calculation versions. Any new metric/read model should carry a stable metric-definition/calculation version and relevant event/source schema version; keep historical versions queryable or disclose recomputation. |

For all current tables below, scope is one organization, aggregation is server-side, and freshness follows the shared live-query contract above. Source labels are written out per row for traceability. Unless called out as a current snapshot, period means the selected date range.

## Implemented: intake and inspection API

`GET /api/v1/organizations/{organization_id}/analytics/intake/` exposes the following registered metrics. The underlying record-level state counts are grouped over records created in the selected period, then interpreted using their state when queried; they are not transition-event counts.

| Metric ID | Definition and calculation | Authoritative source | Period |
| --- | --- | --- | --- |
| `artifacts_received` | Count artifacts created within the selected period. | `intake.Artifact.created_at`; organization through `dataset_version.dataset.organization_id` | Selected period |
| `artifact_bytes_received` | Sum recorded `Artifact.byte_size` for artifacts created in the period; not provider storage usage. | `intake.Artifact.byte_size`, `created_at`; organization through dataset ownership | Selected period |
| `artifacts_scanner_cleared` | Count period receipts whose current state is `clean`. | `intake.Artifact.state`, `created_at`; organization through dataset ownership | Selected period, current state |
| `artifacts_approved` | Count period receipts whose current state is `approved`. | `intake.Artifact.state`, `created_at`; organization through dataset ownership | Selected period, current state |
| `artifacts_failed` | Count period receipts whose current state is `failed`; not failures that occurred during the period. | `intake.Artifact.state`, `created_at`; organization through dataset ownership | Selected period, current state |
| `artifacts_rejected` | Count period receipts whose current state is `rejected`; not rejections that occurred during the period. | `intake.Artifact.state`, `created_at`; organization through dataset ownership | Selected period, current state |
| `inspection_runs` | Count inspection runs created within the period. | `inspection.InspectionRun.created_at`, `organization_id` | Selected period |
| `inspection_failures` | Count period-created runs whose current state is `failed`; not failure transitions during the period. | `inspection.InspectionRun.state`, `created_at`, `organization_id` | Selected period, current state |
| `readiness_assessments` | Count stored readiness assessments for the declared purpose and period; breakdown groups by stored outcome. | `readiness.ReadinessAssessment.organization_id`, `purpose`, `created_at`, `outcome` | Selected period and purpose |
| `pending_scan` | Count current artifacts in `uploading`, `quarantined`, or `scanning`. | `intake.Artifact.state`; organization through dataset ownership | Current snapshot |
| `awaiting_approval` | Count current artifacts in `clean` state. | `intake.Artifact.state`; organization through dataset ownership | Current snapshot |
| `failed_now` | Count current artifacts in `failed` state. | `intake.Artifact.state`; organization through dataset ownership | Current snapshot |
| `artifacts_without_scanner_metadata` | Count period artifacts currently `clean` or `approved` with blank scanner name or version. | `intake.Artifact.state`, `scanner_name`, `scanner_version`, `created_at`; organization through dataset ownership | Selected period, current state |
| `completed_inspections_without_timing` | Count period-created runs currently `completed` with missing `started_at` or `finished_at`. | `inspection.InspectionRun.state`, `started_at`, `finished_at`, `created_at`, `organization_id` | Selected period, current state |

The endpoint also provides distributions: artifact state and format for period-created receipts, inspection state for period-created runs, and stored readiness outcomes for the selected purpose/period. State and format percentages use the relevant included record set as denominator; format output is bounded to the top 12 values plus any remaining “other” group. These are descriptive distributions, not quality or trust scores.

**Known interpretation limits:** `Artifact.state` is a current mutable value and transition timestamps are absent; so failed/rejected/approved/cleared counts describe current states of period receipts, not how many state changes happened within the selected dates. Byte sums are recorded incoming artifact sizes only. Inspection findings are signals, not legal/scientific conclusions. Stored readiness results do not authorize access.

## Implemented: readiness drill-down API

`GET /api/v1/organizations/{organization_id}/analytics/readiness/` reads immutable `readiness.ReadinessAssessment` rows and stored snapshots. Every metric below is organization- and declared-purpose-scoped and uses assessment `created_at` within the selected period, unless a metric specifically describes a bounded latest-per-version subset.

| Metric ID(s) | Definition and calculation | Authoritative source | Period |
| --- | --- | --- | --- |
| `readiness_assessments` | Count all matching stored assessments. | `readiness.ReadinessAssessment.organization_id`, `purpose`, `created_at` | Selected period and purpose |
| `readiness_versions` | Count distinct `dataset_version_id` values with matching assessments. | `readiness.ReadinessAssessment.dataset_version_id` and assessment fields above | Selected period and purpose |
| `readiness_latest_assessments` | Count latest assessment per version within the period/purpose, with a 100-version display cap; response marks truncation partial. | `readiness.ReadinessAssessment.created_at`, `dataset_version_id`, `id` | Selected period and purpose; latest within range |
| `readiness_eligible_assessments`, `readiness_conditional_assessments`, `readiness_review_assessments`, `readiness_blocked_assessments`, `readiness_insufficient_assessments` | Count stored outcomes respectively `eligible`, `eligible_with_conditions`, `requires_human_review`, `blocked`, and `insufficient_evidence`. These are decision outcomes, not a score or grant. | `readiness.ReadinessAssessment.outcome` and assessment fields above | Selected period and purpose |
| `readiness_blocker_occurrences` | Sum blocker code occurrences from the latest assessment shown per version. | Immutable `ReadinessAssessment.snapshot.blockers` | Selected period and purpose; latest-per-version subset |
| `readiness_missing_evidence_occurrences` | Sum missing-evidence code occurrences from the latest assessment shown per version. | Immutable `ReadinessAssessment.snapshot.missing_evidence` | Selected period and purpose; latest-per-version subset |
| `readiness_review_reason_occurrences` | Sum human-review reason code occurrences from the latest assessment shown per version. | Immutable `ReadinessAssessment.snapshot.human_review_reasons` | Selected period and purpose; latest-per-version subset |
| `readiness_snapshot_integrity_gaps` | Count latest assessments shown whose stored checksum differs from SHA-256 of the canonical stored snapshot. | `ReadinessAssessment.snapshot`, `checksum_sha256` | Selected period and purpose; latest-per-version subset |
| `readiness_incomplete_engine_metadata` | Count latest assessments shown with blank engine or profile version. | `ReadinessAssessment.engine_version`, `profile_version` | Selected period and purpose; latest-per-version subset |
| `readiness_assessments_missing_checksum` | Count all matching period assessments with a blank snapshot checksum. | `ReadinessAssessment.checksum_sha256` and assessment fields above | Selected period and purpose |

Outcome distributions and daily/weekly/monthly activity are counts of stored assessments. Blocker, missing-evidence, review-reason, and condition frequencies are stored code occurrences, not a readiness score. Latest-assessment details and these reason frequencies may be truncated at 100 versions / 25 displayed codes; the response declares partial state. Analytics verifies snapshot integrity but does not re-run readiness rules or re-validate evidence referenced by the snapshot.

## Implemented: trust and evidence API

`GET /api/v1/organizations/{organization_id}/analytics/trust/` reads `evidence.Claim`, `ClaimAssessment`, `ClaimEvidenceLink`, and `EvidenceItem`. Period membership is based on the claim/evidence/assessment's own creation timestamp as applicable. Claim status is the latest append-only assessment for each claim created in the selected period, selected as of query time—even if that assessment was recorded after the period end. No assessment means `submitted`/unverified. The response purpose is a governance declaration and does not filter these sources.

| Metric ID(s) | Definition and calculation | Authoritative source | Period |
| --- | --- | --- | --- |
| `claims_received` | Count claims created in the selected period. | `evidence.Claim.organization_id`, `created_at` | Selected period |
| `claims_verified`, `claims_corroborated`, `claims_unverified`, `claims_disputed`, `claims_rejected`, `claims_expired`, `claims_superseded` | Count period-created claims by latest status `verified`, `corroborated`, `submitted`/no assessment, `disputed`, `rejected`, `expired`, or `superseded`, respectively. Keep all statuses distinct; submitted is an unverified declaration. | `evidence.Claim` plus latest `evidence.ClaimAssessment` per claim | Claim creation period; latest status as of query time |
| `claims_with_supporting_evidence` | Count period claims with at least one `supports` link. | `evidence.ClaimEvidenceLink.relation` via claim | Claim creation period |
| `claims_without_supporting_evidence` | Count period claims without a `supports` link. A recorded gap is not a conclusion about truth. | `evidence.ClaimEvidenceLink.relation` via claim | Claim creation period |
| `claims_with_contradicting_evidence` | Count period claims with at least one `contradicts` link; a recorded signal, not a final conclusion. | `evidence.ClaimEvidenceLink.relation` via claim | Claim creation period |
| `claims_accepted_without_support` | Count period claims whose latest status is `verified` or `corroborated` and with no supporting link. | Latest `evidence.ClaimAssessment` plus `evidence.ClaimEvidenceLink` | Claim creation period; status as of query time |
| `claims_with_context_only` | Count period claims with a context link but no supporting or contradicting link. | `evidence.ClaimEvidenceLink.relation` via claim | Claim creation period |
| `claims_without_any_evidence` | Count period claims with no supporting, contradicting, or context link. | `evidence.ClaimEvidenceLink` via claim | Claim creation period |
| `verified_claims_with_contradiction`, `corroborated_claims_with_contradiction` | Count period claims with latest status `verified` or `corroborated`, respectively, and at least one contradicting link. | Latest `evidence.ClaimAssessment` plus `evidence.ClaimEvidenceLink` | Claim creation period; status as of query time |
| `evidence_items_received` | Count evidence items created in the period. | `evidence.EvidenceItem.organization_id`, `created_at` | Selected period |
| `claim_assessments_recorded` | Count append-only assessments created in the period for claims owned by the organization. | `evidence.ClaimAssessment.created_at` through `Claim.organization_id` | Selected period |
| `evidence_items_missing_checksum` | Count period-created evidence items with blank checksum; a data-quality signal only. | `evidence.EvidenceItem.checksum_sha256`, `created_at`, `organization_id` | Selected period |

Additional breakdowns include claims by category/current status, evidence kind, assessment method/status, and claim/evidence coverage. They count recorded metadata and links only. Review signals for accepted-without-support and contradictions are alerts, not a trust score. The current organization analytics does not publish PassportSnapshot revision metrics.

## Source-backed but not implemented analytics

These are candidates for a future catalog/API and are not current production metrics. A value must remain **unavailable**, not zero, until a metric is implemented, its source coverage validated, and tenant/purpose/privacy controls approved.

| Domain / candidate metric | Authoritative source and candidate calculation | Current status and limitation |
| --- | --- | --- |
| Dataset versions created | `datasets.DatasetVersion.created_at` through `Dataset.organization_id`; count versions created in selected period. | Source-backed, not in organization analytics. Version creation is immutable, but schema snapshot comparison needs a canonical fingerprint/definition and versioned calculation. |
| Schema/version differences | Consecutive immutable `DatasetVersion.schema_snapshot` values; compare approved canonical schema fingerprints. | No canonical comparison metric or analysis version is established. Do not treat arbitrary snapshots or declared record counts as verified profiles. |
| Profiling/validation output | Stored inspection results (`InspectionRun.summary`, `Finding`, optional `FindingReview`) and currently supported structured parsers. | No standardized profile metric registry/output contract in organization analytics. Existing CSV/JSON profiling is bounded (20 MB, 25,000 rows, 100 columns, 25 numeric columns). Finding counts can be candidate signals but are not truth, quality scores, or readiness. |
| Inspection duration | `InspectionRun.started_at` and `finished_at`; duration only for completed runs with both timestamps and a non-negative interval. | Source timestamps exist but timing gaps are recorded; no duration metric is currently exposed. Define treatment of retries/cancellations before reporting. |
| Provider storage, retained bytes, egress, processing cost | No authoritative provider-metering source is integrated; `Artifact.byte_size` is incoming recorded size only. | Unavailable. Do not estimate provider usage or cost from intake byte totals or workflow attempts. |
| Passport revisions | `passport.PassportSnapshot.organization_id`, `dataset_version_id`, `revision`, `schema_version`, `created_at`; count snapshots by creation period and revision. | Durable immutable source exists, but no current organization analytics metric. Never expose passport content/checksum as a metric payload. |
| Grant lifecycle activity | `policy.GrantEvent.created_at` and `event_type` through `AccessGrant.organization_id`; count approved/rejected/revoked lifecycle events. | Append-only source exists; not currently in the organization analytics API. A grant is not proof of actual use. |
| Policy decisions | `policy.PolicyDecision.organization_id`, `created_at`, `allowed`, approved action/purpose and reason code; count by recorded decision dimensions. | Append-only decisions exist; not currently in the organization analytics API. A decision is not a successful operation or use metric. Exclude explanations, subject identity, and grant basis. |
| Lineage event activity and coverage | `lineage.LineageEvent`, `LineageEventDataset`, `LineageMappingHistory`, and existing `lineage.coverage` calculation; count recorded facts and reuse the supported coverage method. | Records and coverage logic exist, but lineage analytics is planned, not current. Preserve producer `event_time` vs `received_at`; do not infer missing edges or treat ingest coverage as complete lineage. |
| Completed authorized usage | Requires operation-specific records at successful protected read/download/transform/inference boundaries, with purpose and outcome. | No complete common successful-use source is established. `PolicyDecision` counts authorization attempts/outcomes; selective `AuditEvent` is not a full usage ledger. Do not report total usage until instrumentation coverage is proven. |
| Storage/processing activity beyond intake | Requires authoritative provider meters or durable operation records with defined units and coverage. | Workflow dispatch outboxes are not a processing-cost or complete execution ledger. Unavailable until that source is approved and integrated. |

## Privacy and interpretation rules

- Keep metric queries server-side and organization-scoped. Enforce existing authentication, active membership/API-key scopes, purpose restrictions, and API throttles for every metric source.
- Aggregate only. Do not expose raw values, record locators, filenames, object keys, checksums, claim/evidence text, source URIs, or user/principal identifiers through the catalog API by default.
- Review cohort-size suppression, differencing, and inference risk before publishing distributions. Low counts can reveal facts even when individual rows are hidden; suppression policy must be explicit and consistent.
- Distinguish profile statistics from validation findings, readiness decisions, evidence assessments, Trust Passport content, policy decisions, and actual authorized usage. No aggregate may upgrade one domain's result into another domain's decision.
- Retain empty and partial semantics with provenance. Backfills from current state are snapshots only and cannot create historical transition counts.

## Versioning recommendation

For current live metrics, add a reviewed metric `calculation_version` to the definition/response contract before changing formulas in a backward-incompatible way. For proposed event-fed metrics, store at minimum the event `schema_version`, metric definition/calculation version, aggregation processor version, reporting period or event-time basis, and source-data watermark/as-of time on each published snapshot. Keep versions immutable or explicitly record rebuilds and corrections; never silently reinterpret past values with a new algorithm.