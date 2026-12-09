# SDIX Integrated Architecture

**Status:** Phase 0 repository audit based on `74692ff` and the current working tree, including modified and untracked user changes. The first Trust Loop transformation slice is present in that working tree; this does not mean it is committed, PostgreSQL-validated, or production-ready.

## Product boundary

SDIX is one governed data-intelligence and collaboration platform. Its control plane manages identity, organizations, metadata, policy, workflow, audit, evidence, and orchestration. Its data plane contains private uploads, customer-owned systems accessed through controlled connectors, optional SDIX-managed data services, and isolated analysis workloads. Customers must be able to use external infrastructure without migrating it into SDIX.

The current implementation is a modular Django/DRF monolith. Keep that shape while domain boundaries and operational needs are still evolving. PostgreSQL is the intended control-plane database; `DATABASE_URL` selects it today, and local settings otherwise fall back to SQLite. Existing PostgreSQL connectivity has been confirmed from this workstation, but that check does not establish that the endpoint is a safe test database or that the deployment is production-ready.

## Current-to-target mapping

| Shared capability | Current repository evidence | Gap and direction |
|---|---|---|
| Identity and organization tenancy | Django auth, `organizations.Organization` and `Membership`, role-aware views, scoped API keys in `authn` | Add invitations, explicit role/permission contracts, workspace/resource governance, quotas, and systematic cross-tenant verification. |
| Dataset registry and versions | `datasets.Dataset` and immutable `DatasetVersion`; `projects.ProjectDataset` pins versions | No branch, diff, change request, review/merge, release, or certification lifecycle. |
| Intake and artifact storage | `intake.Artifact`, private quarantine storage, validation, ClamAV adapter, durable scan outbox and workers | Current local filesystem abstraction is not production object storage; add private object-storage adapter, retention/deletion controls, and operational verification. |
| Data inspection and intelligence | `inspection` run/finding/review models and bounded CSV/JSON profiling; `transformations` implements one approved, policy-checked CSV duplicate-removal workflow with output scan, lineage and reassessment | Broaden supported formats/operations and add detector/transformation evaluation; verify the workflow against disposable PostgreSQL and production-like storage/workers. |
| Evidence and audit | `evidence` claims, evidence links and assessments; append-oriented `audit.AuditEvent` | Add integrity/disclosure lifecycle as needed; add a Decision Ledger linking rationale, evidence, policy, alternatives, approval, and outcome. |
| Authorization and governance | `policy.AccessGrant`, `GrantEvent`, `PolicyDecision`, simulations; shared membership and API-key checks | Centralize reusable authorization contracts and ensure every sensitive execution boundary re-checks policy. No national programme governance or disclosure control. |
| Readiness and trust | `readiness.ReadinessAssessment`, `passport.PassportSnapshot` | Trust summaries exist; certification/public disclosure is not implemented. Assessments remain advisory and purpose-bound. |
| Provenance and lineage | `lineage` OpenLineage events, external dataset mapping/history, coverage; transformation input/output lineage; research snapshots | Signed exports and broader lineage verification remain future work. |
| Research | `projects.ResearchProject`, version links, activity log and reproducibility snapshots | No visibility model, collaboration/change review, analysis/visualization studio, or usable notebook runtime. |
| Research execution | `research_execution` immutable environment/execution/attempt/event records; queue endpoint | Queue is intentionally not dispatched. No executor, lease protocol, sandbox, artifact result intake, or code execution. Keep disabled as a runnable-code feature. |
| Developer platform | DRF APIs, scoped API keys, health endpoints, OpenLineage ingestion | No published API contract/versioning lifecycle, SDK, webhooks, connector registry, or external DB workspace. |
| AI Control Plane | Design proposal in `docs/architecture/agent-governance.md` | No agent/task/tool/model registry, provider execution, budgets, human-approval orchestration, or AI evaluation service. |
| Analytics, discovery, exchange | Organization-scoped intake, readiness drill-down and trust/evidence analytics API and manager page over live authoritative records; existing readiness/passport and research foundations | No shared analytics studio, warehouse, discovery catalogue, rights-aware acquisition, exchange workflow, or public listing. Lineage and governance analytics remain planned. |
| National data collaboration | No domain application or statistical disclosure system found | Future domain requiring programme purpose, contributor agreements, federated computation, output disclosure checks, and institutional governance. |

## Canonical domain boundaries

Keep the existing applications as the first owners of their current records. Do not create a second organization, dataset, policy, evidence, audit, inspection, lineage, or execution model. New capabilities should depend on shared service interfaces rather than reach across domains with duplicated rules.

- **Organizations and authorization:** membership, roles, organization ownership, API-key identity and scopes; policy decides purpose/action/resource access.
- **Dataset registry:** dataset identity and immutable versions; external databases should be separate connection resources, not masquerade as uploaded dataset versions.
- **Artifact and intake:** uploaded bytes, validation, quarantine, scan and retention; artifact access is mediated by a storage service.
- **Inspection and evidence:** version-bound findings and evidence references; findings are observations and do not themselves authorize use.
- **Workflow and decisions:** durable state transitions, approvals, policy decisions and later Decision Ledger records.
- **Lineage and versioning:** source references, transformations, derived versions, research snapshots, and external lineage mappings.
- **Research:** project purpose/method, selected version references, activity and reproducibility manifest; project visibility remains distinct from data access.
- **Execution:** control-plane metadata and eventual isolated data-plane runtime; Django web workers never run user code.
- **Connectors:** future external DB/API adapters with least-privilege credentials, encrypted storage, controlled network path, and connector-specific policy checks.

## Shared service dependencies

Product flows should use common tenant resolution, authorization/policy evaluation, version resolution, artifact storage, evidence references, audit/decision recording, workflow approvals, background task dispatch, and structured observability. AI, research, database, discovery, and programme workflows may orchestrate these services but may not implement shadow authorization or independent audit stores.

## Target data flow

```mermaid
flowchart LR
  U[User or developer] --> API[DRF control plane]
  API --> ID[Identity and organization]
  API --> POL[Policy and approvals]
  API --> META[Metadata, versions, evidence]
  API --> WF[Workflow and audit/decisions]
  API --> Q[Durable queue]
  Q --> W[Isolated workers/connectors]
  W --> OBJ[Private object storage]
  W --> EXT[Customer owned systems]
  W --> DB[Optional SDIX managed data plane]
  W --> META
```

This diagram describes the target boundary. Current storage/worker arrangements are documented separately and do not yet provide all isolation properties shown.

## Production guardrails

- No production database or infrastructure operation is part of this architecture audit.
- Verify the identity and environment of a database before any test that creates or modifies data. Never infer safety from a database name.
- Never place credentials in source, snapshots, task payloads, or logs. Use a managed secret mechanism and encryption at rest for connector secrets.
- Keep the control plane unavailable to untrusted execution workloads; use separate identities and narrow protocols.
- New external DB operations begin read-only, bounded, audited, and opt-in; public network exposure is not a prerequisite.
- Data-plane output must pass validation and disclosure controls before it becomes visible or publishable.
