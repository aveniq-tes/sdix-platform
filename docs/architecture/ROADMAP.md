# SDIX Production Roadmap

This roadmap is the prioritized implementation backlog derived from the current repository audit. Historical implementation checkboxes remain in [`../ROADMAP.md`](../ROADMAP.md); this document states the target dependency order and production gates.

## Phase 0 — Audit and alignment (audit complete; review pending)

- [x] Record Git state and protect modified/untracked local work.
- [x] Map existing Django domains, data models, APIs, migrations, tests and documentation.
- [x] Map implemented Trust Loop and AI/execution boundaries.
- [x] Record canonical domain relationships, governance boundaries and architecture decisions.
- [x] Create dependency-ordered backlog and acceptance criteria.
- [ ] Have product/security owners review the target and select the first workflow and non-production environment.

**Exit:** architecture baseline is reviewed, target boundaries accepted, selected implementation slice has a known owner and verified safe development database.

## Phase 1 — Production foundations and complete one Trust Loop slice

### 1A. Production foundation hardening

Dependencies: Phase 0 review. No production mutation as part of development validation.

- Verify environment separation and secret injection; remove accidental secret tracking risk without altering user-local files.
- Establish a dedicated disposable PostgreSQL CI/test database and test against PostgreSQL-specific behavior.
- Verify migration graph/drift and use staged, reversible deployment procedures.
- Implement private durable object-storage adapter and lifecycle/access tests; retain local private storage for development.
- Define worker identity, queue recovery, health/metrics/alerts and resource limits.
- Add backup/restore, retention/deletion, incident response and rollback runbooks.

**Acceptance:** fresh CI database migrates from empty; targeted concurrency/tenant tests use PostgreSQL; object storage has no public access; restore and worker recovery are demonstrated; deployment checks and rollback are recorded.

### 1B. First complete Trust Loop: deterministic structured-data correction

Dependencies: storage/worker safety, explicit review authority, verified development database, reusable policy/audit/lineage interfaces.

**Implementation status:** The first slice is present in the current, uncommitted working tree. Its 14 focused tests passed on isolated SQLite; this is not PostgreSQL or production verification.

- [x] Add a bounded transformation proposal and immutable preview against an exact dataset version.
- [x] Support deterministic CSV exact-duplicate removal; arbitrary Python or SQL is not accepted.
- [x] Require independent approval and re-check purpose-bound policy before execution.
- [x] Execute via durable outbox/worker; create a new quarantined output artifact/version and lineage while preserving source bytes.
- [x] Re-scan and inspect output, then record before/after readiness and a version-bound Passport through owner/admin verification.
- [x] Link findings, evidence, approval and lifecycle events through existing domain records and audit.
- [ ] Run the end-to-end and concurrency-sensitive suite against a verified disposable PostgreSQL database.
- [ ] Validate private durable storage, real ClamAV, broker/worker recovery, monitoring and isolation in a production-like environment.

**Acceptance:** end-to-end PostgreSQL tests cover tenant boundaries, stale policy, approval, retries/idempotency, failure cleanup, source immutability, output hashes, lineage, reassessment and passport scope. No user code runs in Django web workers.

## Phase 2 — Data version control and collaboration

Dependencies: immutable outputs, lineage, workflow/approval, conflict detection and project membership semantics.

- Add data change set/DCR states, reviewers, evidence, base-version pinning, schema/data diff contract and conflict checks.
- Integrate only through explicit approval and version creation; preserve old versions and provide compensating rollback where safe.
- Add release/certification metadata after disclosure and rights review.

**Acceptance:** concurrent base changes detect conflicts; unauthorized review/integration is denied; history is immutable and tenant-scoped.

## Phase 3 — Database Workspace

Dependencies: connector threat model, encrypted secrets, network isolation, audit, policy and worker operations.

- PostgreSQL external connections first; read-only schema discovery and bounded queries.
- Support private customer network paths without requiring public database exposure.
- Add schema observations, safe query limits, profiling and operation monitoring.
- Add MySQL adapter only after connector contract stabilizes; SDIX-managed DB provisioning remains optional and separate.
- Design schema change previews, approvals and compensating migrations before any write capability.

**Acceptance:** credential secrecy, SSRF/egress controls, tenant isolation, time/row/byte bounds, connection validation, audit and failure recovery pass security review.

## Phase 4 — Governed AI and shared evaluation

Dependencies: shared task/tool contracts, policy integration, provider/data terms, Decision Ledger, human approval, budgets and evaluation harness.

- Begin with deterministic tool registry and offline evaluation.
- Add a constrained findings explanation workflow only after redaction and prompt-injection tests.
- Add approved model registry, organization policies, provider adapters and execution budgets.
- Keep recommendations separate from authorized actions.

**Acceptance:** model/tool versions and decisions are traceable; budgets and approvals stop closed; tenant/purpose/version scopes are enforced; golden/synthetic evaluation reports quality and safety regressions.

## Phase 5 — Research and analytics

Dependencies: project visibility/access separation, safe snapshot model, isolated executor, result intake and shared data services.

- Research methods/hypotheses and experiment tracking.
- Visualization and report artifacts over authorized query services.
- Isolated Python/R/statistical runtimes only after executor sandbox rollout gates.
- Analytics reuses common inspection, policy, lineage and evidence services.

**Acceptance:** public project visibility never exposes private datasets; runtime isolation/egress/resource limits and artifact review pass; experiments pin exact inputs and environments.

## Phase 6 — Developer platform and discovery

Dependencies: stable API contracts, connector and rights workflows, data disclosure policy.

- Publish versioned API schema and Python SDK; add webhooks with signature/replay protection.
- Add rights-aware metadata discovery and access requests before any acquisition.
- Support approved government, research, university, international and public catalogues.

**Acceptance:** licensing/provenance/freshness are visible; source terms are respected; no data is copied, published or used for model training by default.

## Phase 7 — National data collaboration

Dependencies: institutional registry, agreements, statistical methodology, federated engine, disclosure controls, legal/institution review and evaluation.

- Programme definitions and contributor agreements.
- Upload, controlled connection and federated contribution modes.
- Approved computation, output disclosure review, suppression, query budgets and statistical quality/uncertainty reporting.
- Pilot narrowly before broader institutional access.

**Acceptance:** ordinary programme APIs never expose raw records; every computation/output is authorized, audited and disclosure-checked; repeated-query inference is controlled; legal and statistical governance is reviewed.

## Cross-phase quality gates

- Automated tests cover meaningful changes; PostgreSQL-specific behavior is not inferred from SQLite.
- Django checks and migration consistency are reviewed before deployment.
- Tenant isolation and object-level authorization are tested through APIs, workers, storage, cache and connectors.
- Migrations run only against disposable/local/test or explicitly approved staging systems; production operations require a separately reviewed release plan.
- No commit, push, merge, deploy, production database operation, credential change or paid service is implied by this roadmap.
