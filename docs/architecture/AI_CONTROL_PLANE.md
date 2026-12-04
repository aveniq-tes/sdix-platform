# AI Control Plane: Target and Current Boundary

**Current status:** No AI execution application or provider integration was found in the Django apps. `docs/architecture/agent-governance.md` is a design proposal. The product prompt's AI Control Plane is future architecture, not implemented functionality.

## Reuse existing foundations

An eventual AI service must reuse organization membership, API-key scopes, policy grants/decisions, audit events, evidence/claim references, inspection findings, versioned research snapshots, workflow/background task infrastructure, and the future Decision Ledger. It must not introduce another tenant, permission, evidence, or audit subsystem. `research_execution` is for planned research runs and currently does not dispatch or run code; it is not an agent platform.

## Shared target concepts

- **Agent definition/version:** owner organization or platform owner, purpose, versioned instructions/configuration, permitted tasks and lifecycle.
- **Model registry/policy:** approved provider/model identifiers, data-handling terms, availability, region, retention, and organization allow/deny policy; no provider key in a model definition.
- **Tool registry:** versioned typed contracts, least-privilege implementation, tenant/resource/action/purpose checks, limits, and redaction behavior.
- **AI execution:** requester, tenant, task, immutable input references, policy version/decision, agent/model/tool versions, budget, state, approvals, evidence references, bounded output and evaluation result.
- **Human approval:** explicit reviewer identity, approved scope, expiry and decision record; approval cannot be inferred from task completion or model confidence.
- **Evaluation:** task-specific golden and synthetic cases, quality/safety measures, false-positive/negative review and regression history.

These concepts are not instructions to create all models now. Start only when a concrete workflow, provider, data policy and operational owner are selected.

## Execution contract

1. Authenticate requester and resolve organization, project, dataset and exact version.
2. Classify purpose and requested action; enforce current policy before any data retrieval.
3. Construct bounded context from authorized references; treat files, metadata, evidence and tool outputs as hostile instructions/data.
4. Run only an allowlisted, versioned tool through shared authorization. Deny unknown tools and scope expansion.
5. Enforce time, tokens, bytes, tool calls and cost budget; record sanitized events.
6. Return observations, inferences, recommendations, uncertainty and evidence references separately.
7. Require human approval for high-impact, rights, privacy, transformation, publication or external-sharing actions.
8. Re-check authorization at execution time; AI never grants itself authority or approves/publishes its own result.
9. Evaluate output and retain a bounded result reference, provenance and decision evidence.

## Explicit prohibitions

- No unrestricted shell, SQL, filesystem, browser, network, storage or database tools.
- No direct customer database credentials or raw secrets in model context.
- No model-generated grant creation/approval/revocation, claim verification, source mutation, public listing or dataset training consent.
- No use of data for provider training by default; provider and retention policy must be explicitly reviewed.
- No agent-specific orchestration frameworks that bypass shared policy, audit, budget, approval and evaluation infrastructure.

## Safe first increment

Implement a deterministic tool registry contract and an offline evaluation harness before connecting a model provider. A first agent workflow may explain existing findings using finding IDs and bounded, redacted summaries; it must not inspect raw files or execute transformations. Provider selection, data residency, retention terms, budget limits and approval ownership are prerequisites to live model calls.

## Acceptance gates

- Cross-tenant, wrong-version, wrong-purpose and revoked-grant requests are denied at the tool boundary.
- Prompt injection in data cannot alter policy, tool allowlist or system instructions.
- Tool inputs/outputs and model context are bounded, redacted and traceable.
- No secrets or raw content are emitted into audit/event logs.
- Budgets, provider failure and approval expiry stop execution closed.
- Evaluation reports quality, safety and regression evidence; a model output is never treated as verified fact without separate evidence review.
