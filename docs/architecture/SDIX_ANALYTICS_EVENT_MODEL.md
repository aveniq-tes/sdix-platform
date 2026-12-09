# SDIX Analytics Event Model Assessment

**Status:** Proposed event contract for approval; no analytics event table, publisher, or consumer is implemented by this assessment. Existing domain tables remain authoritative.

## Goals and non-goals

The proposed events provide reliable event-time facts for organization analytics and rebuildable read models. They must be recorded only after the authoritative domain operation succeeds, use the same transaction as the source change, and carry the minimum information required for aggregation. An event is evidence that a defined domain fact was committed—not a replacement for the source record, policy evaluation, readiness engine, trust assessment, or lineage model.

The model does not turn every database write into an analytics event, make selective audit records comprehensive, guarantee that every historical transition can be recovered, or expose a user activity feed. If the source did not persist a past transition, do not synthesize an event from its current state.

## Source-domain coverage

| Area | Authoritative records and recorded facts | Current history/coverage | Proposed analytics fact (subject to approval) |
| --- | --- | --- | --- |
| Intake | `intake.Artifact`: organization ownership through `DatasetVersion`, creation time, recorded byte size/format, current state, scanner metadata. `ArtifactScanOutboxEvent` dispatches scanning work. | Artifact state transitions are validated, but only current `state` and `updated_at` remain on the artifact; there is no per-transition history. Scan dispatch outbox is a workflow queue, not a complete lifecycle record. | Emit artifact receipt and each committed lifecycle transition from the domain operation, with event time, prior/new state, and only approved aggregate metadata. Never backfill transition events from current state. |
| Inspection and validation | `inspection.InspectionRun` has state and `created_at`/`started_at`/`finished_at`; `Finding` is immutable; `FindingReview` is append-only. | Run state is mutable and not an event log, though selected timestamps persist. Findings and reviews are stored outcomes. `InspectionOutboxEvent` is for workflow dispatch. The current inspection profiler supports bounded CSV/JSON processing only; it is not a general validation history. | Record run requested/started/completed/failed/cancelled and finding/review facts after their writes. Emit outcome categories/counts and approved code/severity metadata, not record locators or descriptions. |
| Dataset versions | `datasets.Dataset` and immutable `DatasetVersion` contain organization via dataset, version number, creation time, recorded byte/record counts, schema snapshot, and provenance declaration. | Version creation is durable and immutable. Schema/provenance content can contain sensitive or revealing metadata and is not automatically suitable for analytics payloads. | Emit version-created and approved schema-change summary facts. Prefer stable schema fingerprints, counts, and format classes; exclude full schema/provenance unless separately classified and approved. |
| Storage and processing | `Artifact.byte_size` and `DatasetVersion.byte_size`/`record_count`; `Artifact` and `InspectionRun` state/outcomes; scan and inspection workflow outboxes. | Recorded input bytes do not equal provider storage usage, retained bytes, egress, CPU time, or cost. Dispatch attempts do not constitute a durable, complete processing-cost ledger. | Emit committed operation type/outcome and approved byte counts only where directly recorded. Do not claim provider usage, compute consumption, or cost absent an authoritative metering source. |
| Readiness | Immutable `readiness.ReadinessAssessment`: organization, dataset version, purpose/action, outcome, engine/profile versions, snapshot checksum, creation time. | Each assessment is a durable decision snapshot. Analytics must consume the stored outcome, never recompute it. Sensitive declared context and snapshot details must not be copied wholesale. | Emit assessment-recorded with outcome, purpose/action when authorized, engine/profile versions, and safe counts/condition codes only if classification review approves them. |
| Evidence and Trust Passports | `evidence.Claim`, `EvidenceItem`, `ClaimEvidenceLink`, append-only `ClaimAssessment`; immutable `passport.PassportSnapshot` with organization/version/revision/schema version/checksum. | Evidence and claim facts are durable, but statements, rationale, titles, URIs, metadata, and checksums may be sensitive. Current organization trust analytics covers claim/evidence records; passport snapshot changes are not currently an analytics stream. | Emit claim/evidence/link/assessment/passport-created or revised facts with category/kind/status/relation/version fields only. Exclude statements, review rationale, source URI, identity, raw metadata, and content/checksums. |
| Governance and access decisions | `policy.AccessGrant`, append-only `GrantEvent`, append-only `PolicyDecision`, and append-only `audit.AuditEvent`. | Grant lifecycle and policy decisions are recorded facts; a grant is not evidence that data was used. Audit uses an explicit allowlist of metadata keys and records only instrumented operations. It is not complete request or usage history. | Emit grant lifecycle and policy-decision facts from their owning services; preserve allow/deny and approved action/purpose/reason codes. Do not include grant basis, explanatory text, subject identity, or infer access from a grant. |
| Lineage | Append-only `lineage.LineageEvent`, `LineageEventDataset`, and `LineageMappingHistory`; `LineageDatasetNode` stores mapping state. | Recorded lineage is available by tenant. Producer-supplied `event_time` differs from platform `received_at`; facets and external names/URIs may be sensitive. A mapping's current value alone cannot replace append-only mapping history. | Emit received lineage and mapping facts with tenant-scoped IDs, input/output direction, and approved mapping references. Preserve producer time and received time separately; do not infer missing graph edges. |
| Authorized organizational usage | Successful governed operations may be represented by `PolicyDecision` and selected `AuditEvent` records, alongside operation-specific source records. | Policy decision measures an authorization result, not a completed read/download/transform. Audit is selective and metadata-minimized; complete successful-use coverage is not established by these records alone. | Add operation-completed facts only at explicitly instrumented authorized-operation boundaries, after success. Include an approved operation/action/purpose and outcome, not principal identity, record-level access detail, or payload. Keep authorization decision and completed usage metrics distinct. |

Source coverage must be reviewed per event type before implementation. Missing source history is a permanent limitation for the affected period unless an independently authoritative history exists; an initial backfill may emit only facts derivable from those sources and must be labeled as a snapshot/backfill, not event-time history.

## Proposed event envelope

Use a stable envelope with an explicit schema version. Names and storage representation are proposals, not a deployed schema.

| Field | Requirement |
| --- | --- |
| `event_id` | Globally unique immutable event identifier, generated once by the domain transaction and reused for all delivery attempts. |
| `event_type` | Namespaced, stable semantic name such as `intake.artifact_state_changed`; do not overload a type when meaning changes. |
| `schema_version` | Positive integer for the payload contract of this event type. Consumers must validate supported versions and fail visibly on unknown versions. |
| `organization_id` | Authoritative tenant identifier required on every organization analytics event. Derive it from the domain ownership chain, do not accept it from a caller-provided payload. |
| `aggregate_type`, `aggregate_id` | Domain entity type and stable opaque ID used for partitioning and per-aggregate sequencing; do not expose these IDs to organization dashboards by default. |
| `aggregate_sequence` | Monotonic sequence/revision per aggregate when the source can provide it. If unavailable, mark ordering as unsupported rather than sorting only by wall-clock time. |
| `occurred_at` | Time the domain fact was committed/occurred according to the source contract. Do not infer it from a later poll or current state. |
| `recorded_at` | Platform time the outbox row was persisted; useful for event lag and clock-skew analysis, not a substitute for `occurred_at`. |
| `producer`, `event_contract_version` | Owning domain and envelope version, independently of the payload schema version. |
| `correlation_id` | Optional sanitized request/workflow correlation value; never an authentication token or raw user-supplied value. |
| `data` | Strict, event-specific allowlisted fields only. No raw artifact content, file/storage key, filename, checksum, claim/evidence narrative, credentials, direct identifiers, or unrestricted domain JSON. |

Do not include user/subject identity by default. If a reviewed metric requires principal-level attribution, separately define purpose, classification, access controls, retention, pseudonymization, and inference review before adding that field. Avoid copying a full model snapshot into the event. Keep identifiers needed for deduplication/provenance inside restricted processing and return aggregate results only.

## Transactional capture and delivery

1. The domain service validates and persists its authoritative change. It creates a minimized outbox row in the same database transaction. If either write fails, neither commits. Event creation belongs in the domain's service boundary, not a post-commit signal that can lose the event after the domain commit.
2. A post-commit task enqueue may wake a publisher quickly, but it is only an optimization. A periodic database poller must recover rows when broker publication or process startup fails. The database outbox is the durable handoff; Celery is the proposed delivery mechanism, not the source of truth.
3. Use at-least-once delivery. A consumer writes its idempotency marker and the corresponding aggregate update in one transaction. Duplicate event IDs must be harmless; conflicting payloads for one ID must be rejected and alerted, not silently overwritten.
4. Track pending/published/processed/dead-letter states, attempts, last safe error code, and timestamps. Do not put sensitive payloads or stack traces into operational error text. Expose backlog age, retry exhaustion, unknown schema versions, and processing failures to operators.
5. Apply bounded exponential backoff with jitter and a maximum attempt policy. A dead-lettered event remains inspectable/replayable under operator controls; do not silently discard it. Separate transient failures from schema/validation failures.

The current `ArtifactScanOutboxEvent` and `InspectionOutboxEvent` must remain owned by their scanning/inspection workflows. They represent work dispatch, contain different lifecycle contracts, and must not be reused, renamed, or treated as complete analytics history. Likewise, `AuditEvent` remains an immutable selective audit record with its allowlisted metadata; do not expand it into a metrics bus.

## Ordering, deduplication, and replay

- Require per-aggregate ordering only where calculations depend on transitions. Prefer an aggregate sequence allocated transactionally. A global total order is unnecessary and should not be assumed.
- Preserve source `occurred_at` and platform `recorded_at` separately. Reject or quarantine implausible clock values according to a reviewed policy; never rewrite event time to make trends appear ordered.
- Key consumer idempotency by `event_id` and record the processor/calculation version. Updates must be deterministic and safe to apply repeatedly. For out-of-order events, either buffer/reconcile by sequence or record a gap and rebuild the affected aggregate; do not silently regress the read model.
- For replay, select an explicit event range and consumer version, write to a versioned staging read model, validate counts/checksums and tenant boundaries, then atomically promote it. Replay must not resend notifications, rerun business decisions, or create new domain events.
- Define retention and deletion together. Retained events and snapshots must not restore data removed under a valid retention request; use approved tombstones or scoped rebuilds and verify that replay respects deletion/retention policy.
- Record source event IDs or equivalent restricted provenance in derived rows so important aggregate values can be traced and reconciled without disclosing underlying records.

## Tenant, privacy, audit, and retention controls

- Derive tenant ownership from the authoritative source and enforce it in event creation, consumer validation, every read-model key/index, query, and API authorization. Reject mismatched source/event tenant IDs.
- Do not allow an event payload to select an organization or purpose. Analytics purpose remains a governed API request constraint and does not authorize access to underlying content.
- Apply data classification and retention to the outbox, broker messages, dead letters, logs, read models, backups, and replay artifacts. Broker delivery should contain only the event ID or similarly minimal reference when feasible; avoid redundant sensitive payload copies.
- Keep audit events distinct. Existing `audit.services.record_event()` filters metadata to `SAFE_METADATA_KEYS`, and audit records are append-only, but calls are selective. They are evidence only for the instrumented operations they describe.
- Review small-group, differencing, and inference risk before publishing aggregate outputs. Use suppression or delay where justified and preserve empty/partial/unavailable states. Never return raw event rows or per-person activity through organization analytics by default.
- Define deletion, retention expiry, access logging, and incident response before production event capture. A replay/archive is still governed data, not a harmless technical backup.

## Approval gates

Before implementation, approve event ownership and exact triggers per domain, the event catalog and payload allowlists, schema evolution policy, per-aggregate sequencing needs, transaction boundaries, service availability/retry objectives, operational alerting and replay ownership, data classification and retention, deletion behavior, and API visibility. If any domain cannot emit an event atomically with its authoritative change, document the weaker capture guarantee and do not describe it as lossless.