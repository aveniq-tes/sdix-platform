# Agent Execution and Tool Governance — Design v0.2

## Rule
Agents are untrusted orchestrators of limited tools, not privileged platform operators. They never receive unrestricted filesystem, database, shell, network, or storage access.

## Task contract
Every task records organisation, dataset/version, requester, task type, purpose, input, tool allow-list, limits, state, result, error code, correlation ID, and review requirement. Tasks cannot silently expand their scope.

## Initial task types
- inspection_explanation: explain a completed inspection report with finding IDs.
- provenance_gap_analysis: summarize missing, disputed, or unsupported provenance claims.
- dataset_summary: summarize approved metadata and inspection output.
- passport_draft: propose a disclosure draft; cannot publish or alter a Passport snapshot.

## Tool allow-list
- dataset_metadata_read
- inspection_report_read
- claim_evidence_read
- policy_check
- report_draft

Each tool validates tenant/version scope, action, purpose, and permissions at invocation. Tool arguments/results are bounded and recorded. Tool outputs do not expose raw sensitive values unless separately authorized.

## Prohibited actions
- Execute uploaded files, macros, shell commands, SQL, or arbitrary code.
- Fetch arbitrary URLs or browse without an explicit bounded research tool.
- Download, train, fine-tune, publish, redistribute, or externally share data without an active exact-scope policy grant.
- Create, approve, reject, or revoke rights grants.
- Verify claims, edit evidence, modify dataset source versions, or publish Passports.
- Change task permissions or tool allow-lists.

## Prompt-injection controls
Dataset text, filenames, metadata, evidence, OCR, and tool results are untrusted content, never system instructions. Preserve source identifiers, quote only bounded content, use structured tool outputs, and isolate user content from system/developer instructions. Tool-call schemas are validated and unknown tools are denied.

## Output contract
Outputs distinguish `observed`, `inferred`, `recommendation`, `uncertainty`, and `evidence_refs`. Every factual finding must reference inspection/claim/evidence IDs where possible. Confidence is not a truth guarantee.

## Human oversight
High-impact, rights-related, privacy, disputed, or uncertain conclusions require review. Agent completion never equals dataset approval. Reviewer decisions are separate append-only records.

## Runtime budgets
Per-task maximum tool calls, elapsed time, input/output bytes, model tokens, and cost are enforced. Provider outages or policy failures stop execution; no silent fallback to a less secure provider.

## Implementation order
1. Task and tool-call audit models.
2. Deterministic tool registry and scope checks.
3. Provider adapter behind a strict interface.
4. Prompt-injection/security tests.
5. Human review workflow.
6. Cost limits, retries, observability.
