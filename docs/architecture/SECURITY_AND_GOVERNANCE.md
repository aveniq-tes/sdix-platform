# Security and Governance Architecture

This document states current boundaries and target controls. Existing code or a successful local connection is not evidence that production controls have been deployed.

## Current controls found

- Django authentication, organization membership roles, hashed scoped API keys, and DRF authentication/throttle configuration.
- Organization ownership on datasets/projects and tenant-filtered APIs; policy grants and purpose/action decisions with simulation separated from authorization.
- Private quarantine storage, content/type/size validation, streamed checksums, fail-closed malware scanning, durable outbox and stale-work recovery.
- Version-bound evidence, findings, readiness snapshots, passports, lineage, research snapshots and execution records with several append-only or immutable model guards.
- A bounded CSV transformation path requires a separate owner/admin decision and current transformation grant, re-checks authorization in the worker, quarantines new outputs for scanning, and refuses verification until output inspection completes. Its focused tests passed on SQLite; PostgreSQL, production workers and object storage are not verified.
- Production settings enforce secret/host configuration and default to HTTPS redirect outside debug; shared Redis and private scanner configuration are deployment concerns.

These are component-level controls. Tenant enforcement, operations, and deployment settings still need systematic security review and production validation.

## Security boundaries

| Boundary | Required rule |
|---|---|
| User/API to control plane | Authenticate, resolve organization membership, validate object ownership, enforce scopes and policy, and audit sensitive reads/writes. Default deny. |
| Control plane to database | Use least privilege, TLS, secret injection, connection limits, backups, monitoring, and tested restore procedures. Never run unverified DB tests or migrations against production. |
| Control plane to object storage | Private buckets/containers, encrypted transport/storage, tenant-scoped keys, short-lived authorized access, checksums, retention and deletion controls. |
| Control plane to external DB/API | Future connector service uses outbound allowlisting or private connectivity, least-privilege credentials, read-only defaults, bounded query/timeout/rows, no public customer exposure requirement, and access audit. |
| Queue to worker | Durable idempotent messages carry identifiers and minimal metadata, not secrets or data bytes. Workers use distinct identity, lease/state checks, bounded resources, and retry/dead-letter controls. |
| Worker to untrusted files/data | Parse in constrained process; resource/time limits; no unrestricted egress; treat inputs and generated output as hostile; scan/validate output before registration. |
| Research workload to platform | Separate executor and strong per-run sandbox, no shared Django secrets, host mounts or runtime sockets, default-deny network, immutable runtime references and verified teardown. This is not implemented. |
| AI/model/tool to protected data | Only approved tools with tenant/version/action/purpose checks on every call; bounded context/output; no direct authority to change grants or publish; human approval for high-impact actions. AI execution is not implemented. |
| Project visibility to data rights | Visibility of a research project is independent from dataset access. Public project metadata cannot disclose a private linked dataset. |

## Tenant isolation requirements

Every organization-owned object lookup must begin from an authorized organization or a validated parent resource. Serializer input may not select another tenant's owner field. Background tasks must re-resolve organization and version relationships rather than trusting queue payloads. Storage keys, cache keys, idempotency scopes, lineage mappings, exports and API-key identities must include tenant context. Add tests for list/detail/create/update, cross-tenant foreign keys, API keys, workers, storage, and concurrent transitions.

Do not rely solely on `Model.clean()`/`save()` for authorization or referential invariants: bulk updates and direct ORM operations can bypass those hooks. Use transactions, constraints and service-level validation appropriate to each invariant.

## Decision Ledger target

Keep `AuditEvent` as a record of activity. Add a separate append-only decision record when a domain needs rationale, linked to actor/system, decision type and outcome, evidence IDs, policy/rule version, alternatives where known, approver, algorithm/model version, expected impact, and later verification. It should reference—not duplicate—source findings, policy decisions, transformation/version records, AI tasks and passport snapshots. Sensitive payloads and raw dataset values do not belong in either record.

## Statistical disclosure target

National/programme workflows require purpose/legal-basis and methodology records, contributor-controlled access, approved federated computation, output auditing, query budgets, suppression (including complementary suppression), repeated-query inference protections, disclosure review, uncertainty and representativeness evaluation. Aggregation alone is not anonymity. No raw contributed rows may be available through ordinary programme APIs, reports, dashboards or agents.

## Production gates

Before a production launch, assign owners and verify:

- threat model and independent tenant-boundary/security review;
- production secrets management and rotation, credential-free logs, and safe local secret handling;
- PostgreSQL TLS, least privilege, backup/restore and recovery objectives;
- private object storage, lifecycle/retention, malware scanning and access checks;
- queue, worker identities, retry/recovery and alerting;
- no user-code execution until executor/sandbox isolation gates pass;
- rate limits/shared cache, API inventory, monitoring, incident response and kill switches;
- data retention/deletion, privacy, licensing, jurisdiction and institutional/legal review;
- CI checks, migrations review and staged deployment/rollback evidence.

Never put secret values in documentation, shell output, tests, Git history, task payloads, or architecture records. Local `.env` files in the current working tree are user changes and are intentionally outside this audit's documentation edits.
