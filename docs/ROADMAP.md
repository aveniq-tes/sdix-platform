# SDIX Engineering Roadmap

This file preserves the historical implementation milestones and their recorded status. The current evidence-based target architecture, dependency order, production gates, and acceptance criteria are maintained in [`architecture/ROADMAP.md`](architecture/ROADMAP.md). Review that roadmap before starting new production work; a checked milestone here does not imply production deployment or security certification.

## Milestone 0 — Bootstrap
- [x] Repository baseline, Django scaffold, health endpoint
- [x] CI workflow authored
- [ ] Codespaces verification
- [x] CI dependency, Django, migration, and test checks passed in GitHub Actions (2026-11-27)
- [ ] Local Codespaces test run confirmed

## Milestone 1 — Tenant and dataset registry
- [x] Organisation and membership models
- [x] Basic roles and tenant-scoped queries
- [x] Dataset metadata API
- [x] Sequential immutable version records (application layer)
- [x] Schema/provenance declaration fields
- [x] Initial automated tests authored
- [x] API-key authentication and scope enforcement implementation
- [x] API-key issue/revoke/expiry lifecycle
- [x] API-key tests authored
- [ ] Security review

## Milestone 2 — Secure intake
- [x] Tenant-authenticated upload endpoint
- [x] CSV/JSON/TXT allowlist and limited format validation
- [x] Private quarantine storage with random object names
- [x] Configurable byte limit and streamed SHA-256
- [x] Artifact lifecycle model and state-transition guard
- [x] ClamAV stream scanner adapter and quarantine worker
- [x] Stale scan recovery and fail-closed handling
- [x] Scanner and intake tests authored
- [ ] Live ClamAV integration verified
- [ ] Duplicate detection
- [ ] Sandboxed parsers/resource isolation
- [ ] Production private object storage

## Milestone 3 — Evidence and audit
- [x] Immutable claim/evidence records and claim-evidence links
- [x] Append-only assessment history and scoped review state
- [x] Human-only verification and no self-verification rule
- [x] Tenant-scoped claim/evidence/review APIs
- [x] HTTPS-only external references (no fetching)
- [ ] Evidence disclosure policies and file attachments
- [ ] Integrity metadata
- [x] Append-oriented audit events (API/model layer)
- [x] Tenant-scoped audit read API

## Milestone 4 — Rights and policy enforcement
- [x] Purpose/action grant model and subject/version scoping
- [x] Pending/approve/reject/revoke lifecycle events
- [x] Evidence required for grant approval
- [x] Central default-deny policy evaluation service
- [x] Baseline tenant role decisions and sensitive-action grants
- [x] Policy decision records and audit events
- [x] Stable policy reason codes and human-readable decision explanations
- [x] Administrator-only dry-run policy simulation with candidate-grant diagnostics
- [x] Policy simulation audit event and API-key scope
- [x] Regression test for older matching grants beyond the 100-item diagnostic window
- [x] Policy-change simulator: proposed grant and simulated revoke, before/after matrix, impact counts, immutable snapshot and audit event
- [x] Policy-change simulation regression tests (85 total CI tests passed)
- [x] Policy-change simulator verified in GitHub Actions (27 Nov 2026)
- [x] Official OpenLineage Python client network integration test (START + COMPLETE)
- [x] Lineage coverage report: unlinked datasets, incomplete runs, and stale-version mappings
- [x] Trust Passport embeds purpose-specific readiness snapshots and mapped lineage evidence
- [x] 87 tests passed in GitHub Actions (27 Nov 2026)
- [x] Explicit CI test-module discovery and zero-tests guard
- [x] 52 automated tests passed in GitHub Actions (2026-11-27)
- [ ] Integrate PEP checks into all sensitive data operations
- [ ] Security review of grant matching and policy simulation

## Milestone 5 — Inspection engine
- [x] Run lifecycle and tenant-scoped API
- [x] Scanner-clean artifact requirement
- [x] CSV/JSON structural and quality profiling
- [x] Missingness, duplicates, type mix, numeric summaries/outliers
- [x] Email/phone pattern findings with raw values redacted
- [x] Finding locators and append-only review events
- [ ] Background worker for larger datasets
- [ ] Additional formats and cross-field checks
- [ ] Runtime verification and resource/security review

## Milestone 6 — Dataset readiness assessment
- [x] Purpose-specific, version-bound assessment profiles
- [x] Join scan state, inspection findings, evidence-backed claims, and rights simulation
- [x] Distinguish eligible, conditional, human-review, blocked, and insufficient-evidence outcomes
- [x] Immutable, checksummed assessment snapshots
- [x] Tenant-scoped API and regression tests

## Milestone 7 — OpenLineage interoperability
- [x] OpenLineage event schema-compatible ingestion (START/RUNNING/COMPLETE/FAIL/ABORT/OTHER)
- [x] Tenant-bound API-key ingestion and scoped permissions
- [x] Idempotent event hashing
- [x] Job/run/event and external dataset observation records
- [x] Facet value redaction (names and hashes only)
- [x] Owner/admin external-to-SDIX dataset mapping with append-only history
- [x] Tenant-scoped lineage query API and regression tests
- [x] CI: 77 tests passed (27 Nov 2026)
- [ ] Integration test using the official Python client against a live endpoint
- [ ] Automated mapping suggestions and lineage coverage report

## Milestone 8 — Agent governance
- [ ] Task contracts, tool allow-list, execution limits
- [ ] Policy checks per tool action
- [ ] Prompt-injection-resistant content handling

## Milestone 9 — Trust Passport
- [x] Immutable version-bound snapshot model
- [x] Canonical JSON SHA-256 integrity digest
- [x] Claims, evidence, rights, inspection, security, and audit summaries
- [x] Organisation-restricted visibility only
- [ ] Disclosure controls and approved public redaction workflow
- [ ] Signature/export verification

## Milestone 10 — Data exchange
- [ ] Discovery, rights-aware listing, request/approval, fulfillment

## Milestone 11 — Production readiness
- [ ] PostgreSQL and production private object storage
- [ ] Deployment automation, observability, rate limits
- [ ] Security review and incident process
- [ ] Billing after core reliability

A milestone is not complete until its tests have been run and reviewed.

## Current code map and architecture alignment (2026-12-04)

This section records the implementation observed in the current Django checkout. A checked item above may represent an application-level milestone; it does not certify production deployment, PostgreSQL behavior, operational readiness, or end-to-end integration unless a corresponding verification is named.

| Domain | Existing implementation | Boundary / not yet established |
|---|---|---|
| Organizations and tenancy | `apps.organizations` provides organizations, memberships, role checks, and tenant-owned resource patterns; `apps.authn` provides authentication and scoped API-key primitives. | Tenant isolation is enforced in application queries and permissions. No database row-level security guarantee was established. Invitation lifecycle and broader enterprise identity governance remain incomplete. |
| Dataset/artifact lifecycle | `apps.datasets` provides dataset metadata and immutable-by-application versions; `apps.intake` provides private quarantine artifacts, scanning, and an outbox. | Dataset versions are not branches or change sets. Production object-storage configuration and deployment validation remain outstanding. |
| Inspection and findings | `apps.inspection` queues version-bound runs through an outbox and Celery tasks; profilers create findings, and finding reviews are represented separately. The API applies 20 MiB and 25,000-record run limits; the inspector also enforces byte, row, column, numeric-column, and finding limits. | Inspection is background-dispatched, but worker deployment/health and resource isolation require environment verification. The parser reads bounded artifacts into memory; it is not an isolated arbitrary-code environment. |
| Evidence and audit | `apps.evidence` stores claims/evidence and append-oriented assessments; `apps.audit` provides immutable-at-model-layer tenant audit events and an allow-listed event writer. | Model restrictions do not stop privileged database changes. No tamper-evident external audit archive or complete Decision Ledger was found. |
| Rights and policy | `apps.policy` models purpose/action grants and lifecycle events, and `evaluate_access` records default-deny decisions. | A policy engine is not a policy enforcement point until each sensitive operation calls it. The repository roadmap already tracks this integration gap. |
| Readiness, lineage, passport | `apps.readiness`, `apps.lineage`, and `apps.passport` provide version/purpose-bound assessments, OpenLineage-compatible metadata, and immutable checksum-bearing passport snapshots. | These are connected domain capabilities, not a single end-to-end workflow guaranteeing that every state change is authorized, audited, and reproducible. |
| Research | `apps.research_activity` and `apps.research_execution` provide research metadata, snapshots, execution state, attempts, and events. Queueing currently records metadata and returns `not_dispatched`; the documented scope excludes an executor. | There is no isolated compute runtime, dispatch/lease/recovery system, or safe execution of user code in the Django process. |
| Other target domains | Existing projects, API, task, and audit foundations can be reused. | No complete Data Version Control workflow, external database workspace/connectors, AI Control Plane/provider gateway, MCP integration, broad discovery/exchange, or national statistical/federated analysis system was identified in this checkout. |

`apps.intelligence` has no substantive implementation in the inspected tree; profiling and inspection currently live in `apps.inspection`. Do not add a second profiling system under that app without a concrete boundary and migration plan.

## Prioritized engineering backlog

The order below prioritizes a trustworthy shared foundation and limits parallel domain models. Acceptance criteria are required before treating a work item as complete.

### P0 — Close operational integrity gaps in the existing Trust Loop

- **Affected apps:** `audit`, `policy`, `research_execution`, `intake`, `inspection`, `readiness`, `passport`, `lineage`.
- **Dependencies:** Existing models and service boundaries; no new domain app required.
- **Risk:** Business state and its corresponding audit/evidence may diverge on failures; queue/worker operational claims can exceed what deployment actually guarantees.
- **Acceptance:** Every protected state transition and its required audit/decision evidence commit atomically; injected audit-write failures roll back both; inspection dispatch/recovery and integrity failures have explicit bounded outcomes; deployment documentation distinguishes tested local behavior from production configuration; health/worker checks and storage behavior are exercised in the target PostgreSQL/private-storage environment.
- **Progress:** Policy decision persistence and research execution queue creation are now transactionally coupled to their audit writes in the application service/view boundaries. Regression tests prove rollback when audit persistence fails. This is a narrow fix, not a claim that every app transition has been audited atomically.

### P1 — Complete tenant, identity, policy enforcement, and decision provenance

- **Affected apps:** `authn`, `organizations`, `policy`, `audit`, `evidence`; then all apps that expose protected operations.
- **Dependencies:** P0 transaction boundaries and a defined operation inventory.
- **Risk:** A default-deny evaluator provides no protection for an endpoint that never invokes it; application-level tenant filters can regress silently.
- **Acceptance:** A reviewed matrix maps every organization-owned object and sensitive action to authenticated principal, tenant scope, policy check, and audit event; negative cross-tenant tests cover each API family; authorization changes and decisions link to immutable evidence/policy inputs; PostgreSQL constraints or row-level security are evaluated explicitly rather than assumed; decision records capture outcome, reason, policy version/input references, and approval where applicable.

### P2 — Data Version Control on top of existing dataset versions and lineage

- **Affected apps:** `datasets`, `lineage`, `policy`, `audit`, `evidence`; likely a focused extension to `projects` after domain review.
- **Dependencies:** P1 authorization/provenance contract; immutable version IDs and lineage references.
- **Risk:** Naive copying of production datasets, ambiguous conflict resolution, and unreviewed integration can corrupt or disclose customer data.
- **Acceptance:** Change sets reference immutable base versions; diffs are deterministic and bounded; concurrent changes detect conflicts; reviews/approvals are tenant- and purpose-scoped; integration creates a new immutable version with lineage and rollback/compensation evidence; no production branch is mutated in place.

### P3 — Database Workspace, initially read-only PostgreSQL metadata inspection

- **Affected apps:** `organizations`, `policy`, `audit`, `projects`, plus a connector boundary only after secrets and network controls are designed.
- **Dependencies:** P1 policy enforcement, secret-management contract, outbound network restrictions, and isolated connector execution.
- **Risk:** Customer credentials or a connector can expose SDIX internals or customer systems; unsafe SQL can mutate customer data.
- **Acceptance:** Credentials never enter normal audit/log output; outbound egress is allow-listed and blocks private/control-plane targets; initial connector role is read-only; schema/table/column exploration is tenant-authorized and audited; SQL is parameterized, bounded, timed out, and isolated; no customer DB is publicly exposed.

### P4 — AI Control Plane foundations and governed execution

- **Affected apps:** `organizations`, `policy`, `audit`, `evidence`, `projects`, `research_execution`; add an AI app only after its ownership contract is approved.
- **Dependencies:** P1 identity/policy/decision provenance and P0 execution reliability.
- **Risk:** Prompt injection, confused deputy, provider data egress, permission escalation, duplicate side effects, and hallucinated success.
- **Acceptance:** Agents/tools are versioned and allow-listed; each tool action is authorized server-side for user, organization, resource, and current policy; model output is untrusted data; restricted actions require unexpired, single-use approval bound to execution and resource version; provider selection enforces organization data-sharing policy with no unsafe fallback; retries are idempotent or compensated; every outcome links to evidence and audit. This checkout does not currently contain this control plane.

### P5 — Research and Analytics execution runtime

- **Affected apps:** `research_activity`, `research_execution`, `datasets`, `evidence`, `audit`.
- **Dependencies:** P0 state/audit reliability, P1 authorization, isolated compute and resource quota design.
- **Risk:** Arbitrary user code in Django/Celery workers, resource exhaustion, egress, and non-reproducible results.
- **Acceptance:** User code runs only in isolated, quota-limited execution; no ambient platform credentials; network and data mounts are scoped; executions record immutable inputs, environment, versions, logs policy, and outputs; cancellation, crash recovery, and retries have tested idempotency semantics.

### P6 — Developer platform and rights-aware data discovery/exchange

- **Affected apps:** existing API/authn/policy/audit/datasets/lineage; new exchange capabilities only after rights workflows are specified.
- **Dependencies:** P1 policy contract and P2 version/provenance semantics.
- **Risk:** API keys with broad scopes, discovery leaking existence/metadata, or acquisition violating licence/consent terms.
- **Acceptance:** API scopes are least-privilege and revocable; webhooks are signed/replay-resistant; discovery filters by rights before returning metadata; access requests and fulfillment are auditable; no publication/training use is enabled by default.

### P7 — National statistical collaboration and federated analysis

- **Affected apps:** organizations, policy, audit, evidence, lineage, readiness, plus separately bounded programme/contribution/federation services.
- **Dependencies:** P1 authorization and decision provenance, P3 connector isolation, P5 isolated compute, legal/institutional governance review.
- **Risk:** Re-identification through small cells, repeated queries, biased coverage, or raw-data exposure across programme participants.
- **Acceptance:** Programme purpose/legal basis and contributor permissions are explicit; raw data stays isolated; query budgets and disclosure controls include small-cell and complementary suppression plus repeated-query protections; outputs include uncertainty/coverage assessment and are human-approved; privacy review determines when differential privacy is appropriate; publication and deletion are independently audited.

### Cross-cutting implementation rules

- Reuse `organizations`, `datasets`, `intake`, `inspection`, `evidence`, `audit`, `policy`, `lineage`, `readiness`, `passport`, and `research_*` where their responsibilities fit; do not create duplicate registries or profilers.
- Keep control-plane metadata and customer data-plane execution/storage separate. Never treat successful API/model checks as proof of production isolation.
- PostgreSQL-specific locking, constraints, and concurrency behavior must be tested on PostgreSQL. SQLite tests are useful for application logic but do not establish those properties.
- Each backlog item requires migration review, tenant-negative tests, failure injection for transaction boundaries, API compatibility review, and documentation of what remains unverified.
