# Rights & Policy Enforcement Engine — Design v0.3

## Principle
Having access to a dataset does not grant every possible use. The platform evaluates a specific subject, dataset/version, action, purpose, and context. Unknown, conflicting, missing, expired, or revoked permissions fail closed.

## Core terms
- Policy Enforcement Point (PEP): API/service/worker that requests authorization before an action.
- Policy Decision Point (PDP): central decision service.
- Policy Information Point (PIP): membership, dataset scope, version, grant, evidence, lifecycle, and context data.
- Policy Administration Point (PAP): grant creation, approval, expiry, and revocation workflow.

## Action vocabulary
Actions are distinct: metadata.read, inspect, profile, read, download, transform, annotate, embed, evaluate, inference, fine_tune, train, publish, share, redistribute, delete, approve, revoke. The system must not collapse these into a generic access permission.

## Purpose
Examples: internal_quality_review, research_analysis, model_training, model_evaluation, product_service, publication, commercial_redistribution. Purpose must be explicit and validated against the allowed vocabulary; user-supplied arbitrary purpose strings are not authorization.

## Grant scope
Grant fields: tenant, dataset, optional version scope, subject (user or organization), action, purpose, grantor, stated legal/contractual basis, evidence reference, created time, effective window, and expiry. A dataset-wide grant may be version-aware only when that scope is explicitly chosen. New versions must not inherit version-specific grants.

## Lifecycle
- pending: recorded but not effective.
- active: approved and within effective window.
- revoked: revoked by authorized party.
- expired: outside the time window.
- rejected: not approved.

Grant and approval/revocation events are append-only. Effective state is derived from the lifecycle history. A grant cannot be made active solely by AI. Rights-holder/contract evidence is recorded but not legally adjudicated by the platform.

## Initial policy rules
1. Tenant membership is required for tenant-local baseline actions; external sensitive actions require a matching grant and the granted subject identity.
2. Metadata read within a tenant: allow to active members, subject to later disclosure controls.
3. Write operations: allow only appropriate membership roles.
4. Auditor: read/review only; no dataset write or grant administration.
5. High-impact use (training, fine-tuning, redistribution, publication, external sharing, download): require a matching active grant with exact action and purpose and applicable dataset/version scope.
6. No grant, wrong purpose, wrong version, expired grant, revoked grant, or ambiguous scope: deny.
7. Every real decision is recorded with policy version, subject, resource/version, action, purpose, result, reason code, explanation, matching grant reference if any, and request/task correlation.
8. Policy decisions must be checked at execution time, not only when a task is queued.

## Policy-check endpoint authorization

- Active members of the dataset-owning organisation may evaluate policy for that dataset.
- External users may evaluate grant-controlled actions only when they are the direct user subject of a grant for that dataset/action or an active member of an organisation named as a grantee on such a grant.
- Unrelated authenticated users receive a not-found response before a policy decision or audit event is written. This prevents cross-tenant decision/audit pollution and reduces dataset-existence disclosure.
- API keys remain bound to their issuing organisation and cannot use the policy-check endpoint to evaluate another organisation's dataset. The API-key user must also have an active membership in the dataset-owning organisation.
- External subject access to this endpoint is not data access; protected operations must independently enforce authorization at execution time.


## Explainability and simulation

Policy responses use stable reason codes plus a human-readable explanation. The policy simulator is an administrative preview, not an authorization decision and not a substitute for the execution-time check.

Endpoint:
- POST /api/v1/datasets/{dataset_id}/policy-simulations/

Request fields:
- subject_user: active user UUID to evaluate
- action: registered action
- purpose: registered purpose
- dataset_version: optional version UUID belonging to the selected dataset

Access:
- Only active dataset-organisation owners and admins may simulate.
- API keys require the policy.simulate scope.
- Simulation activity is recorded in the organisation audit log.
- The response does not disclose grant basis text or evidence contents.

Response includes:
- allowed and stable reason_code
- human-readable explanation
- policy_version
- dry_run=true and decision_will_be_recorded=false
- summary checks and bounded candidate-grant diagnostics
- grant lifecycle status, purpose/subject/version match flags, and blockers
- a truncation flag if the diagnostic candidate list exceeds its maximum size

The simulator does not create PolicyDecision records or issue permissions. The protected operation must call the real evaluator again when it executes, because grants can change after preview.

## MVP boundary
Implement policy service and grant/decision models first; integrate PEP checks into dataset download/train/publish only when those operations exist. Avoid pretending that a grant proves lawful rights or that the platform is a legal compliance certification service.

## Implementation status
The policy app implements grant creation, lifecycle history, a central default-deny evaluator, persistent authorization decisions, and an administrator-only dry-run simulator. The simulator explains purpose, subject, version, and lifecycle mismatches without creating authorization decision records. Real sensitive operations are not yet integrated because download, training, publication, and exchange operations do not exist. Tests are authored and must pass in CI and Codespaces before this milestone is considered verified.


## Policy-change preflight simulator

POST /api/v1/organizations/{organization_id}/policy-change-simulations/ supports operation=grant and operation=revoke. It computes the current access result and proposed result for bounded subject/version combinations. It does not create grants, approve/revoke grant lifecycle events, or persist PolicyDecision records. Results are immutable, checksummed snapshots and audit logged. API-key scopes: policy.change.simulate and policy.change.read. Owners/admins only.

A proposed grant requires an active user subject, action, purpose and evidence reference. It is simulated as if created and approved/active; the result explicitly says it is hypothetical. A revoke requires an active or scheduled grant. Organization-subject revocation may evaluate active members (maximum 100); dataset versions are limited to 50 and total matrix rows to 1,000. Truncation is reported. Protected operations must still re-check policy at execution.
