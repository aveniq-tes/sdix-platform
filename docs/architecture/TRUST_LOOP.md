# Trust Loop: Current Workflow and Target Contract

**Status:** The first deterministic CSV transformation workflow is implemented and tested on an isolated SQLite database: proposal, independent approval, policy-authorized execution into a new quarantined version, existing scan and inspection, then owner/admin verification with reassessment and Passport evidence. Broader transformation support, PostgreSQL concurrency verification, and production storage/worker validation remain open.

## Current implemented path

| Trust stage | Current implementation | Evidence / limitation |
|---|---|---|
| Ingest | `intake.Artifact`, upload validation, private quarantine storage, SHA-256 and scan outbox | Original bytes remain quarantined; deployed private object storage is still a production gap. |
| Inspect/profile | `inspection` run lifecycle and CSV/JSON inspectors | Runs require clean artifacts and are bounded. Findings are deterministic profiles such as missingness, duplicates, type mix, numeric summaries/outliers and redacted contact patterns. |
| Diagnose | `Finding` records with severity, category, locator and remediation text; `FindingReview` records review state | Findings can be reviewed, but there is no cross-finding diagnosis service or evaluation registry. |
| Propose | `transformations.TransformationProposal` with immutable CSV preview, finding/evidence links, risk, purpose and impact | One deterministic operation is supported; transformations are not yet extensible across formats. |
| Approve | Append-only `TransformationApproval` | Active owner/admin decision required; proposer cannot approve their own proposal. |
| Transform | `TransformationExecution`, policy decision, durable outbox, immutable output `DatasetVersion` and quarantined artifact | Output must pass existing malware scanning and inspection before verification. |
| Reassess | Separate `TransformationVerification`, source/output readiness records and bounded comparison | Owner/admin verification is required after clean scan and completed output inspection. |
| Certify/share | Output `PassportSnapshot` includes transformation lineage/evidence | Passport records assessment evidence; it does not imply public certification or publication. |

## Target end-to-end contract

1. **Ingest:** validate format and size; preserve original bytes; record uploader, source, rights declaration, checksum and storage state; quarantine until malware checks pass.
2. **Inspect/profile:** use a bounded, versioned inspection profile; record deterministic method, version, scope and evidence references. Treat unsupported formats as unsupported, not clean.
3. **Diagnose:** group findings only when evidence supports a shared cause; distinguish observation, inference and uncertainty; retain severity, confidence, location and method.
4. **Propose:** create a transformation proposal against an exact input version. Include operation/rule and implementation digest, parameters, expected impact, privacy/risk notes, preview output, reversibility and evidence.
5. **Approve:** resolve current actor authority and purpose-specific policy; capture independent approval for risky changes. A model recommendation is never approval.
6. **Transform:** execute in a bounded worker/data-plane context. Revalidate policy, source checksum and approval at execution; write a new output version; never overwrite the source; record logs and lineage without raw values or secrets.
7. **Reassess:** inspect the output version with explicit profiles; compare before/after results; verify expected effects and detect regressions; retain both assessments.
8. **Certify:** create a Passport snapshot from specific, reproducible evidence and intended use. Public disclosure requires a separate rights, privacy, redaction and human approval workflow.

## Contracts and safeguards

- The unit of transformation is an immutable input version plus a versioned operation and bounded parameters.
- A preview is advisory and is not an execution authorization. Execution rechecks policy and approval to handle stale decisions.
- Failed or partial outputs are private, unregistered, and recoverable/cleanable by an explicit lifecycle.
- A transformation is not successful until output hashes, schema/format checks, lineage, and post-transform inspection are recorded.
- Preserve original scan/inspection/assessment evidence; new versions receive new evidence rather than rewriting historical results.
- Risk classification and approval rules are explicit and deterministic. AI can draft a proposal but cannot broaden scope or execute it.

## Implemented first slice — deterministic duplicate-row removal

The `transformations` app, API, migrations, worker/outbox flow and focused tests are present in the current working tree. The workflow supports one bounded CSV operation, reuses the canonical dataset, artifact, inspection, policy, evidence, audit, readiness, Passport and lineage domains, and preserves source bytes. The focused suite currently contains 15 tests and has passed on isolated SQLite; PostgreSQL concurrency behavior, deployed storage, real scanner/worker operations and production isolation remain unverified. Do not treat this local result as a production gate or add arbitrary Python/SQL execution as a shortcut.

## Implementation contract — deterministic duplicate-row removal

This is the focused first end-to-end slice. It supports one operation, `drop_exact_duplicate_rows`, on bounded CSV artifacts. It does not accept code, SQL, expressions, URLs, arbitrary file paths, or arbitrary transformation plugins. Exact duplicate deletion is classified as **medium risk** because repeated records can be meaningful; every execution requires a separate owner/admin approval and an active `dataset.transform` grant for the recorded purpose.

### Entities and relationships

- `TransformationProposal` belongs to one organization, dataset and immutable source version; pins one completed inspection run, its clean source artifact, the artifact storage key and SHA-256; records creator, operation, bounded parameters, purpose, deterministic preview/impact and risk; links to findings from that exact run and same-tenant evidence. Finding/evidence links are sealed after creation. The only supported scope is the whole dataset; only exact duplicate CSV rows are removed.
- `TransformationApproval` is a separate append-only decision related to one proposal. It records approved/rejected, reviewer, rationale and timestamp. Only an active organization owner/admin may decide, and the reviewer must differ from the proposer. One decision per proposal in this initial workflow.
- `TransformationExecution` records queued/running/succeeded/failed execution state, request actor, queue-time and execution-time policy decisions, operation digest, error code, bounded worker lease and references to output version/artifact. Execution records are retained and terminal states cannot be rewritten.
- `TransformationVerification` is a separate one-to-one state record (pending/running/completed/failed). On success it references the output inspection, before/after readiness snapshots, bounded before/after metrics and the new output Passport. “Completed” means the verification workflow ran; a blocked/review/insufficient readiness outcome remains visible and is not upgraded to certification.
- A transformation-specific durable outbox event dispatches queued executions. Existing `DatasetVersion`, `Artifact`, `InspectionRun`, `Finding`, `ReadinessAssessment`, `PassportSnapshot`, `PolicyDecision`, `AuditEvent` and finding/evidence records remain canonical; do not duplicate these domains.

### Service responsibilities

- `preview_tabular_transformation`: parse under existing 20 MiB/25,000-row/100-column limits; validate the single operation and source format; return output bytes internally plus a sanitized summary (row counts, duplicate count, schema); never put cell values in preview or audit data.
- `create_proposal`: tenant-resolve source version/run/artifact; validate all finding/evidence links; compute and persist preview and source checksum; classify risk deterministically; record audit in the same transaction.
- `decide_proposal`: enforce active owner/admin and independent reviewer; append one immutable approval/rejection and audit atomically.
- `queue_execution`: require approved proposal and authorized active tenant member/API-key organization; persist `evaluate_access(... action=dataset.transform, dataset_version=source)` and reject on denial; create execution plus outbox atomically.
- `execute_transformation`: in worker context lock execution, claim a bounded lease, revalidate approval, current membership, source storage key/checksum/version and current policy; compute output; create a new immutable dataset version and quarantined artifact with a durable event for the existing scanner. Source version/artifact remain unchanged. The output cannot be inspected or exposed as clean until the existing scan completes.
- Existing scan worker: processes the output scan event. Once clean, an authorized caller starts inspection through `POST /api/v1/datasets/{dataset_id}/versions/{output_version_id}/inspection-runs/`; the transformation API does not bypass the existing inspection lifecycle.
- `complete_verification`: owner/admin confirms the completed output inspection; create after-readiness, bounded before/after comparison, output Passport and audit. Verification remains separate from execution and cannot complete if scanning or inspection failed.
- `dispatch/recover`: use the durable outbox and idempotent execution identity; retry only safe pre-output failures, and never create a second output version for the same execution.

### Lifecycle and state transitions

```mermaid
stateDiagram-v2
  [*] --> proposed
  proposed --> withdrawn
  proposed --> approved: independent owner/admin decision
  proposed --> rejected: independent owner/admin decision
  approved --> queued: execution grant allowed
  queued --> running: worker claims execution
  queued --> failed: dispatch exhausted
  running --> succeeded: output created
  running --> failed: no output committed
  succeeded --> verification_pending: output scan queued
  verification_pending --> verification_running: clean scan and completed inspection; owner/admin confirms
  verification_running --> verification_completed: reassessment and passport recorded
  verification_running --> verification_failed: required verification step fails
```

Proposal state is separate from approval, execution and verification state. A failed execution before its output transaction commits leaves no new version. If output storage succeeds but the database transaction fails, the unreferenced private object is removed as compensation. If post-output verification fails, retain the private output version and record verification failure for operator recovery; never rewrite or silently delete immutable evidence.

### Authorization and API boundaries

- `POST /api/v1/datasets/{dataset_id}/versions/{version_id}/transformations/`: authenticated non-auditor organization member with API-key scope `transformations.write`; source run must be completed and belong to this exact version, source artifact must be clean, finding IDs must belong to this run, and evidence must belong to the same organization and dataset/version scope.
- `GET /api/v1/datasets/{dataset_id}/versions/{version_id}/transformations/` and `GET /api/v1/transformations/{proposal_id}/`: active organization member with `transformations.read`; tenant mismatch returns 404.
- `POST /api/v1/transformations/{proposal_id}/decision/`: active owner/admin with `transformations.approve`; reviewer cannot be the proposer; decision is append-only.
- `POST /api/v1/transformations/{proposal_id}/executions/`: authorized active organization member with `transformations.execute`; requires approved proposal and persisted current policy allow decision for `dataset.transform` at the pinned source version. AI or API-key identity does not change the approval requirement.
- `GET /api/v1/transformation-executions/{execution_id}/`: active organization member with `transformations.read`.
- `POST /api/v1/transformation-executions/{execution_id}/verify/`: active owner/admin with `transformations.verify`, after the existing scan and inspection workers complete.

All lookups are constrained by membership and API-key organization before object details are returned. The worker rechecks approval, source ownership/checksum and policy at execution time. API acceptance only queues work; it does not imply successful execution or verification.

### Failure and compensation

- Invalid operation, malformed input, out-of-scope findings/evidence, stale source checksum, unapproved proposal, revoked grant, wrong tenant or scanner failure fails closed before output registration.
- Outbox dispatch is idempotent; duplicate delivery observes the existing terminal execution or lease and cannot create another output version.
- Source data is never modified. Temporary generated bytes are memory-bounded; private storage written before commit is explicitly deleted on rollback.
- After version/artifact commit, inspection/readiness/passport failures set verification failed and retain the output and all preceding records for a controlled retry. Retry may create new verification evidence, not a second transformation output.
- Audit records contain IDs/statuses/counts only, never cells, credentials, scanner raw payloads, or full parameters.
- Rollback is compensating: mark the output as not verified/withdrawn through a future governed lifecycle and create a new version from a valid source. Do not delete immutable versions or reverse-update their contents.

### Test scenarios

Test proposal acceptance and immutable preview; reject unsupported operation, malformed parameters, non-completed/wrong-version inspection, dirty artifact, cross-tenant finding/evidence and missing evidence. Test owner/admin approval, member/auditor denial, proposer self-approval denial, rejection immutability and tenant isolation. Test execution denial without approval or active transform grant, grant revocation after queue, source checksum drift, duplicate task delivery, dispatch failure and audit rollback. Test successful CSV transformation, scanner rejection, source checksum/file preservation, exactly one new output version/artifact, inspection completion, before/after counts/findings/readiness, output Passport content/digest, lineage input/output references, append-only audit records, verification failure recovery, sanitized audit metadata and cross-tenant API reads. Run database-sensitive tests only against an explicitly identified disposable development/test database.

## Acceptance criteria for the Trust Loop

- An end-to-end test begins with a retained source artifact and ends with a distinct output version and a new readiness result.
- Source checksum and bytes are unchanged.
- Every finding and transformation references its input version, method/version and evidence.
- Unauthorized, stale-policy, unapproved, cross-tenant, malformed, over-limit, or failed operations cannot publish an output.
- The preview is deterministic and bounded; the execution result can be reproduced or its limitations are explicit.
- Before/after evidence is visible to authorized reviewers, with no raw sensitive values in audit events.
- Passport content states scope, method, limitations and exact source/output versions; it makes no universal trust claim.
