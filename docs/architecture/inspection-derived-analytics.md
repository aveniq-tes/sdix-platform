# Inspection-Derived Analytics

Status: investigation only. This note describes how authoritative intake and inspection records could support dataset and platform analytics; it does not add an analytics API, read model, or permission.

## Sources and possible metrics

All metrics must be calculated from stored lifecycle records, not by inspecting contributed content again or interpreting finding text as a conclusion.

| Metric | Authoritative source and definition | Freshness and limitations |
| --- | --- | --- |
| Inspection runs created | `inspection.InspectionRun.created_at`, counted by the run's stored `organization_id` and selected reporting period | Live aggregate at query time; this measures requested runs, not unique datasets. |
| Inspection outcomes | `InspectionRun.state` grouped by `created_at` period; report queued, running, completed, failed, and cancelled distinctly | State is the current run state, not a transition event history. Label period semantics accordingly; do not infer when a state transition occurred. |
| Completion latency | `finished_at - started_at` for completed runs with both timestamps | Current stored duration; exclude incomplete records and disclose the eligible denominator. Do not infer queue wait or scanner duration. |
| Inspection failure counts | Failed runs grouped by stable `error_code`; suppress raw exceptions and contributed values | Live aggregate; report missing/unknown error codes separately rather than guessing causes. |
| Finding counts | `inspection.Finding.created_at`, grouped by the parent run's `organization_id` and stored `category` / `severity` | Findings are signals, not proof of data quality, compliance, or scientific validity. Count each immutable finding identity once. |
| Review outcomes | Append-only `inspection.FindingReview` counts by `status` and review `created_at` | This is review activity, not a mutable current finding status; a finding can have multiple appended reviews. |
| Intake lifecycle volume | `intake.Artifact.created_at`, recorded `byte_size`, format, and current state, filtered through dataset-version ownership | Artifact state is current state. Do not present current failure/rejection totals as historical transition counts. Recorded byte totals are not provider storage usage. |

Dataset readiness or trust metrics must continue to use their own authoritative stored assessment/evidence records; inspection findings must not substitute for those decisions.

## Freshness and response contract

- Live SQL aggregates over authoritative records are the appropriate first implementation; there is no evidence here requiring snapshots, materialized views, or a separate analytics store.
- Each response should state `generated_at`, selected reporting period, organization scope, metric definitions, and whether incomplete records were excluded. For duration metrics, also return the eligible sample count.
- Do not silently backfill absent lifecycle timestamps or treat an empty period as fabricated historical zero activity. Return explicit empty/partial state where applicable.
- If later measurements justify caching, cache only bounded aggregate results, partitioned by organization and filters, with an explicit cache freshness window.

## Tenant and data-minimization boundaries

- Dataset analytics must resolve one organization server-side and constrain every query by the authoritative run/artifact ownership chain. Require an active organization membership or the existing organization-bound API-key scopes, plus the endpoint's server-side read permission.
- Never rely on frontend filtering. Do not combine organizations for tenant-facing reports. Platform-wide summaries belong only to the existing privileged operator analytics surface and must not expose tenant-level rows or identities without a separately approved purpose and authorization.
- Aggregate state, counts, durations, categories, severities, governed error codes, and explicitly defined byte totals only. Do not expose raw artifact contents/cells, filenames, original filenames, storage keys, checksums, source text, finding descriptions/locators, reviewer identity, or personal/sensitive values through aggregate analytics.
- Findings and reviews are immutable/append-only source records. Analytics is read-only and must not change inspection state, findings, review history, or any authorization decision.

## Implementation gate

Before exposing these metrics, define the report period and freshness contract in the API, verify organization isolation and source-domain permissions, bound date ranges and query volume, and add tests for empty/incomplete records, tenant separation, and aggregate-only responses. Current inspection models provide lifecycle timestamps and privacy-safe codes, but do not provide a complete state-transition history; any historical transition metric must wait for an authoritative event source rather than infer events from current state.