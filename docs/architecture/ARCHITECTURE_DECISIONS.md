# Architecture Decision Record Index

This ledger records repository-level decisions and the evidence behind them. New decisions should be added with context, choice, alternatives, consequences, status and date. It is not the runtime Decision Ledger described in `SECURITY_AND_GOVERNANCE.md`.

## ADR-001: Keep a modular Django monolith for the current foundation

- **Status:** Accepted.
- **Context:** Existing domains are implemented as Django apps with shared control-plane records and no evidence that service extraction is required.
- **Decision:** Preserve the modular monolith; define domain ownership and service boundaries before splitting deployables.
- **Consequences:** Shared transactions and permission services are practical; cross-app imports and query boundaries need review as complexity grows.
- **Evidence:** `backend/config/settings.py`, installed apps, and current architecture overview.

## ADR-002: PostgreSQL is the target control-plane store; SQLite is a local fallback

- **Status:** Accepted for development architecture; production deployment not verified.
- **Context:** Settings parse `DATABASE_URL` into Django's database configuration and otherwise select SQLite. PostgreSQL driver is present.
- **Decision:** Preserve PostgreSQL as the production target and require an explicitly identified non-production database for PostgreSQL integration tests.
- **Consequences:** A local successful connection proves connectivity only. Do not run migrations/tests until database environment is verified; do not use SQLite-only success to claim PostgreSQL behavior.

## ADR-003: Customer data infrastructure remains optional and outside the control-plane database

- **Status:** Accepted target direction; connector implementation pending.
- **Context:** Product requirements allow customer-owned databases and optional SDIX-managed infrastructure.
- **Decision:** Represent external connections as controlled data-plane resources. Do not force customer data into platform tables or expose customer databases publicly.
- **Consequences:** Requires encrypted credentials, least-privilege connector identities, private networking/egress controls, query limits and operation audit before use.

## ADR-004: Original data and version history are immutable

- **Status:** Accepted and partly implemented.
- **Context:** Dataset versions and research snapshots have application-level immutability checks; intake retains private source artifacts.
- **Decision:** Transformations create new versioned outputs with checksums, evidence and lineage; never silently rewrite an original.
- **Consequences:** Storage lifecycle, failed-output cleanup, retention and reproducibility must be explicit.

## ADR-005: Readiness and passports summarize evidence; they do not grant permission

- **Status:** Accepted and implemented in current assessment design.
- **Context:** Readiness composes scans, inspection, claims/evidence, declared context and policy preview. Passport snapshots summarize version-bound evidence.
- **Decision:** Keep authorization at the protected operation boundary and re-evaluate current policy there. Keep public disclosure separate.
- **Consequences:** A favorable historical assessment cannot authorize future or different-purpose use.

## ADR-006: Research code must be isolated from the Django control plane

- **Status:** Accepted; executor not implemented.
- **Context:** Research executions currently persist pinned metadata and queue state only. Existing security architecture treats code and outputs as hostile.
- **Decision:** Django may validate and record execution requests but must never run user code. Use a separately identified, strongly isolated executor after rollout gates pass.
- **Consequences:** Do not deploy queue state as a working compute feature; implement executor authentication, sandbox, egress denial, resource limits and artifact intake as separate reviewed stages.

## ADR-007: Shared AI governance, no AI authority escalation

- **Status:** Accepted target direction; no runtime AI service found.
- **Context:** Agent governance exists as a design document, not an implemented application.
- **Decision:** Any future AI flow must reuse policy, audit/Decision Ledger, evidence, approval and evaluation services; recommendations are non-authorizing.
- **Consequences:** Provider/data terms, registry, budgets, redaction, evaluations and human approval are prerequisites to production model calls.

## ADR-008: Preserve local work and avoid publication during the audit

- **Status:** Active constraint for this work.
- **Context:** The checked-out branch has modified and untracked files, including local `.env` files; its associated PR is already merged.
- **Decision:** Do not reset/switch/stage/commit/push or edit the unrelated local files. Documentation work stays scoped to architecture documents.
- **Consequences:** Any future code publication requires a reviewed, separate change set and fresh branch/PR intent; secrets must never enter it.
