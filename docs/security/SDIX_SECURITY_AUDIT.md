# SDIX Security Audit — Historical Snapshot

> **Reconciliation note (2026-12-08):** This report is a historical snapshot of branch `fix/ci-workflow-build-paths` at `74692ff7bee5ce8ab77b543ddb47037f0357033d`. It is not a current security assessment of branch `feat/private-object-storage` at `e0bcae52e2046ffcb63122b71c014cfaf2eb6163`, and the findings and verification claims below must not be used as current deployment approval. In particular, the current inspection implementation uses `Finding.identity_key` and a `(run, identity_key)` uniqueness constraint, not the old `(run, code)` rule described below. The current tree also includes mini-admin and production-configuration changes that the historical audit did not review. On 2026-12-08, `config.tests` and `apps.mini_admin.tests` passed (91 tests) on an isolated in-memory SQLite database; Django `check` and `makemigrations --check --dry-run` passed with dotenv loading disabled. PostgreSQL concurrency and production integrations were not verified.

**Historical audit date:** 2026-12-04
**Branch:** `fix/ci-workflow-build-paths`
**HEAD:** `74692ff7bee5ce8ab77b543ddb47037f0357033d`
**Scope:** Read-only source and working-tree audit

## 1. Executive security assessment

The repository has substantial tenant-scoping and lifecycle protections, including organization-membership checks, API-key organization binding, private quarantine storage, protected model transitions, and append-only audit and policy models. The implementation is not yet adequate to support governed external execution or transformation workloads.

The working-tree secret-handling weakness has been removed from the ignore configuration: root and backend environment files are now ignored and their example allowlists are explicit. `.env` and `backend/.env` remain present in the worktree and must not be read or disclosed.

## Milestone 1 remediation status

| Task | Status |
|---|---|
| Environment-file ignore rules | Implemented: root and backend environment files are ignored; example files remain explicitly unignored. Verified only through `git check-ignore` filename checks. |
| Research execution policy boundary | Implemented with the existing policy grant subsystem: queueing requires an active membership, exactly one pinned project dataset version, and an active approved `research.execute` grant. The resulting attempt is bound to the exact `PolicyDecision`. A future-dispatch revalidation service is provided, but no live dispatcher/worker claim path currently calls it. |
| Inspection lease fencing and duplicate findings | Implemented: `attempt_count`/`started_at` fence writes under row locks, stale workers cannot complete or fail, and `(run, code)` uniqueness prevents duplicate finding codes. PostgreSQL concurrency still requires integration verification. |
| Readiness provenance | Implemented: inspection runs record artifact storage key, checksum and byte size; inspection records verified live SHA-256/size; readiness reopens the private object under a 20 MiB bound and fails closed on unavailable, mismatched, oversized or changed content. Live object-storage replacement and PostgreSQL behavior remain unverified. |
| PostgreSQL audit immutability | Documented design below; not implemented or runtime-verified. |
| Focused tests | Added/updated source tests. `manage.py makemigrations --check --dry-run`: passed, "No changes detected". Python compileall: passed. Focused Django test attempts were inconclusive and not claimed passed; a PostgreSQL test database state/re-run prevented a clean isolated result. |

Confirmed security and correctness weaknesses are:

1. **High — Research executions can be queued without policy evaluation or approval.**
2. **High — Stale inspection workers can persist findings or complete a run after lease reclaim.**
3. **High — Audit and policy append-only guarantees are bypassable by direct `QuerySet.update()`/`QuerySet.delete()` operations and are not protected by database row-level security.**
4. **Medium — Policy decisions are evaluated without locking or snapshotting the grant lifecycle, allowing concurrent grant revocation to race execution.**
5. **Medium — Readiness does not verify checksum/size bindings or current stored bytes at decision time.**

No confirmed cross-organization API read or modification path was identified in the reviewed endpoint surfaces. This does not establish database row-level security or protection against direct ORM access.

## 2. Files and components inspected

The audit included source and working-tree content under:

- `backend/apps/organizations`
- `backend/apps/authn`
- `backend/apps/datasets`
- `backend/apps/intake`
- `backend/apps/inspection`
- `backend/apps/evidence`
- `backend/apps/audit`
- `backend/apps/policy`
- `backend/apps/readiness`
- `backend/apps/lineage`
- `backend/apps/passport`
- `backend/apps/projects`
- `backend/apps/research_activity`
- `backend/apps/research_execution`
- `backend/apps/transformations`
- Relevant `backend/config` settings and Celery configuration
- `.gitignore`
- The actual working-tree diffs for policy and research-execution changes

The repository was verified as branch `fix/ci-workflow-build-paths` at HEAD `74692ff7bee5ce8ab77b543ddb47037f0357033d`. Existing modifications and untracked files were preserved. No `.env` or `backend/.env` contents were inspected or disclosed.

## 3. Current security architecture

### Organization identity

Organizations are modeled with `Organization` and active `Membership` rows. Membership roles are owner, administrator, member, and auditor (`backend/apps/organizations/models.py`).

Most organization, dataset, project, evidence, inspection, readiness, lineage, passport, and audit API views require an active membership and filter resources through it. API-key requests are additionally constrained to the API key's organization.

### Authentication and API-key scopes

`APIKeyAuthentication` validates a bearer key secret, expiry, revocation, user activity, and owner/admin membership (`backend/apps/authn/authentication.py:6-27`).

`APIKeyScopePermission` requires the view's method-specific scope set to be a subset of the key scopes (`backend/apps/authn/permissions.py:4-16`). API keys are prevented by model validation from being issued to inactive or non-owner/non-admin memberships (`backend/apps/authn/models.py:29-40`).

### Policy and protected operations

The policy engine evaluates active membership or grant scope, purpose, dataset, version, subject, expiry, and lifecycle state (`backend/apps/policy/services.py:51-294`). Persisted decisions are created with `evaluate_access` (`backend/apps/policy/services.py:295-330`).

The transformation implementation re-evaluates policy at queue and execution time and binds the policy decision to the execution (`backend/apps/transformations/services.py:264-290`, `558-610`). This is stronger than the research-execution control plane, which is currently metadata-only.

### Private storage and intake

Artifact keys are server-generated under organization/dataset/version paths. Quarantine storage rejects public URLs and protects against symlinks and escaping paths (`backend/apps/intake/models.py:12-22`, `backend/apps/intake/storage.py:13-57`). Uploads are checksum-sized and assigned private quarantine state.

### Audit

Audit events contain organization, actor, event type, target type/id, correlation ID, and allowlisted metadata (`backend/apps/audit/models.py:6-25`, `backend/apps/audit/services.py:1-24`). The model raises `ValidationError` on instance update/delete.

## 4. Tenant isolation findings

### TSI-1 — No confirmed cross-organization API bypass

**Severity:** None confirmed
**Status:** Confirmed absence for the reviewed endpoints, not proof of database isolation

Representative endpoints filter both active membership and API-key organization:

- Datasets: `backend/apps/datasets/views.py:94-102`, `142-150`
- Evidence: `backend/apps/evidence/views.py:41-48`, `79-85`
- Projects: `backend/apps/projects/views.py:37-42`, `84-126`
- Passport: `backend/apps/passport/views.py:103-112`
- Audit: `backend/apps/audit/views.py:11-25`
- Readiness: `backend/apps/readiness/views.py:14-20`, `44-47`

**Potential impact:** Cross-tenant direct object references appear to be rejected or hidden in these paths.

**Why this is not an approval:** The reviewed Django backend has application filtering but no verified PostgreSQL row-level security policy, policy-based role, or database owner boundary.

### TSI-2 — Queryset filtering is inconsistent with direct ORM access

**Severity:** High
**Confirmed:** Architectural weakness
**Affected areas:** All applications; especially audit, policy, lineage, inspection, passport, and artifact services

**Scenario:** A background task, management command, or future AI executor using a privileged Django connection can call a global `objects.filter()` or `objects.update()` and bypass API and membership filtering.

**Impact:** Cross-tenant access or mutation if workload credentials are overprivileged or compromised.

**Recommendation:** Introduce tenant-bound service methods or explicit tenant context for every cross-tenant-sensitive operation. Enforce worker database identities and least-privilege roles, and do not assume API filtering is a database boundary.

**Regression test:** Add PostgreSQL integration tests proving a worker identity cannot select or mutate rows outside a supplied organization context.

## 5. Policy enforcement findings

### POL-1 — Research execution queue bypasses policy and approval

**Severity:** High
**Confidence:** Confirmed
**Affected files:** `backend/apps/research_execution/services.py:8-25`, `backend/apps/research_execution/queue_views.py:17-40`

**Evidence:** `queue_execution()` only verifies the execution state and pinned snapshot/environment checksums. It creates `ExecutionAttempt` and transitions the execution to `QUEUED`. It never:

- Calls `evaluate_access()` or `simulate_access()`.
- Requires purpose-bound policy authorization.
- Requires a human approval record.
- Revalidates the requester’s membership at the execution service boundary.

The API view verifies membership and non-auditor role, but no policy or approval check exists below the view.

**Exploit/failure scenario:** A user with `projects.write` and an active member role creates a planned execution, then queues it even if no grant authorizes the action/purpose, or no approval exists.

**Impact:** Unauthorized governed execution and a false control-plane state for external workloads.

**Recommendation:** Add an authoritative policy evaluation and an approval binding to `queue_execution()`, and require a policy decision tied to the exact project, snapshot, environment, actor, action, purpose, and tenant. Re-evaluate immediately before any future dispatch or worker claim.

**Regression test:** Deny queueing for missing, expired, revoked, purpose-mismatched, version-mismatched, or membership-invalid access; prove no attempt or audit record is created on denial.

### POL-2 — Policy grant race is not serialized

**Severity:** Medium
**Confidence:** Confirmed code path
**Affected files:** `backend/apps/policy/services.py:295-330`, `backend/apps/policy/services.py:51-294`

**Evidence:** `evaluate_access()` is atomic, but it does not lock matched `AccessGrant` rows or latest `GrantEvent` rows. `simulate_access()` reads latest lifecycle state and expiration from separate queries. A grant revocation can commit after those reads but before the protected operation consumes the decision.

**Scenario:** Policy evaluation returns allowed, an administrator revokes the grant, and the protected operation proceeds using the already-created allowed `PolicyDecision`.

**Impact:** A short-lived authorization decision can survive concurrent revocation and become the basis for protected activity.

**Recommendation:** Lock the candidate grant rows and latest grant events in one defined order, or persist and enforce a monotonically immutable grant revision/cycle. Re-evaluate immediately before execution and reject stale policy versions.

**Regression test:** Run concurrent policy evaluation and grant revocation on PostgreSQL, asserting the result is serializable and no execution starts after revocation commits.

### POL-3 — Human approval is not bound generically

**Severity:** High
**Confidence:** Architectural weakness

The transformation implementation binds an owner/admin approval to a proposal. Research execution and future external execution have no analogous approval model or execution-time verification.

**Recommendation:** Create an approval token or record bound to actor, tenant, resource version, purpose, policy decision, snapshot, environment, and expiry. Verify it again in the dispatch and claim paths.

**Regression test:** Revoke approval, change policy, or mutate snapshot/environment, then verify dispatch is denied.

**Milestone 1 status:** The research queue now uses the existing `AccessGrant` approval lifecycle rather than a duplicate generic approval subsystem. The grant must be approved, active, tenant/dataset/version/purpose scoped, and backed by evidence. Queue attempts record the resulting `PolicyDecision` ID and scope in the append-only execution event. Dispatch-time re-evaluation remains required before external execution.

## 6. Audit integrity findings

### AUD-1 — Append-only enforcement is model-level only

**Severity:** High
**Confidence:** Confirmed
**Affected files:** `backend/apps/audit/models.py:20-25`, `backend/apps/policy/models.py:67-72`, `backend/apps/policy/models.py:94-108`, `backend/apps/inspection/models.py:13-56`, `backend/apps/research_execution/attempt_models.py:67-87`

**Evidence:** Instance `save()` and `delete()` methods raise validation errors, but Django `QuerySet.update()` and `QuerySet.delete()` do not invoke those methods. No source evidence establishes PostgreSQL triggers, database privileges, or row-level policies preventing mutation/deletion.

**Scenario:** An administrative shell, compromised application process, or overprivileged worker executes `AuditEvent.objects.filter(...).update(...)` or `...delete()`.

**Impact:** Audit metadata or records can be altered or removed without an application-visible event.

**Recommendation:** Enforce append-only with PostgreSQL privileges/triggers and a separate audit writer role. Deny UPDATE and DELETE for application roles. Add a verification mechanism or external signed chain if audit tampering must be detectable.

**Regression test:** Under PostgreSQL, attempt ORM queryset update/delete and SQL-level update/delete using application and audit roles; only the audit writer should insert and neither application role should mutate or delete.

**PostgreSQL immutability design (not runtime-verified):**

- Create separate database roles: a narrowly scoped audit writer and application/service roles that cannot own audit tables.
- Grant audit writers `INSERT` and, where operationally required, `SELECT`; revoke `UPDATE` and `DELETE` on audit and policy history tables.
- Revoke table ownership and DDL on retained tables from application roles. Table owners or a migration role should be separate from runtime identities.
- Add `BEFORE UPDATE OR DELETE` triggers on audit, policy, approval, execution, attempt, finding, readiness, and grant lifecycle tables to raise an exception. Triggers remain defensive even if application code bypasses Django methods.
- Use append-only sequences for event ordering and include organization, actor, target, correlation ID, policy/approval revision, and snapshot digest.
- Verify immutability with PostgreSQL integration tests using real application and audit roles, covering Django queryset operations and direct SQL.
- Add partition retention/export or external signed/attested export only after in-database controls are verified. The source-only audit cannot claim these controls exist.

### AUD-2 — Audit failure rollback is implemented for some operations

**Severity:** Low
**Confidence:** Confirmed positive control
**Affected files:** `backend/apps/policy/services.py:295-330`, `backend/apps/research_execution/queue_views.py:17-41`, `backend/apps/policy/tests.py:99-112`, `backend/apps/research_execution/tests.py:207-223`

`evaluate_access()` and queueing wrap audit/policy writes in transactions and have tests asserting rollback on audit failure. This is a meaningful control, but it does not cover every protected operation.

**Recommendation:** Apply the same transaction/audit-failure rule to future execution, approval, export, policy, and external database operations.

## 7. API and background-task findings

### API-1 — Secret ignore rule permits local environment files

**Severity:** Medium
**Confidence:** Confirmed
**Affected file:** `.gitignore:36`

**Evidence:** `.gitignore` contains `!/backend/.env`, negating `backend/.env` at line 19; it also does not contain a positive ignore rule for root `/.env`, while `.env.*` is ignored and `!.env.example` is allowed. The worktree contains `.env` and `backend/.env`, but no contents were inspected.

**Scenario:** A broad `git add -A` or IDE plugin stages environment files, exposing credentials.

**Impact:** Repository or CI secret disclosure.

**Recommendation:** Remove `!/backend/.env` and `/!.env`, retain ignore entries for `.env` and `backend/.env`, and commit only `.env.example` placeholders. Add secret scanning and a pre-commit/pre-receive block.

**Regression test:** Verify `git check-ignore -v .env backend/.env` reports them ignored and staging a simulation excludes them.

**Milestone 1 status:** Remediated in `.gitignore`. Verification uses filename-only `git check-ignore --no-index -v -- .env backend/.env .env.example backend/.env.example`; no environment-file contents are read.

### API-2 — Inspection stale-worker completion lacks lease revalidation

**Severity:** High
**Confidence:** Confirmed code path
**Affected file:** `backend/apps/inspection/services.py:16-64`

**Evidence:** A worker locks and claims a run, releases the transaction lock, inspects outside the transaction, and later:

- Adds findings with `Finding.objects.bulk_create()`.
- Sets the run to `COMPLETED`.
- Does not reselect or revalidate `started_at`, `attempt_count`, or the owning lease token.

There is no lease token on `InspectionRun`.

**Scenario:** Worker A claims a run. Ten minutes pass, worker B reclaims it. Worker B starts attempt two. Worker A finishes later and bulk-creates findings and marks the run completed. Worker B can subsequently add or mark results too.

**Impact:** Stale findings, stale summaries, duplicate findings, and overwrite of newer attempt state.

**Recommendation:** Add a unique attempt/lease token, revalidate it under `select_for_update()` before every finding write/completion, and make stale workers fail atomically. Add a unique `(run, attempt, code)` constraint or finding batch identity if duplicate delivery remains possible.

**Regression test:** PostgreSQL concurrent reclaim test with two workers: only one fenced attempt may add findings or complete the run; stale completion and stale failure must be ignored.

**Milestone 1 status:** The worker now re-locks and compares `started_at` plus `attempt_count` before findings/completion/failure writes. `Finding(run, code)` is a unique database constraint, with source de-duplication and `ignore_conflicts=True`. PostgreSQL concurrent reclaim verification remains required.

### API-3 — Readiness is not content-bound at decision time

**Severity:** Medium
**Confidence:** Confirmed for current code
**Affected files:** `backend/apps/intake/models.py:39-67`, `backend/apps/inspection/models.py:10-43`, `backend/apps/readiness/services.py:49-108`

**Evidence:** Readiness uses the latest artifact and latest completed run but has no provenance fields binding storage key, artifact digest/size, dataset version, and verified snapshot. It validates a clean state and completed run, but not whether the stored bytes still match the recorded checksum or whether the run inspected that exact artifact version.

**Scenario:** Artifact metadata or private object bytes change after verification; the version remains unchanged and readiness can read a clean artifact/completed run that does not represent current bytes.

**Impact:** Incorrect readiness eligibility and passport evidence.

**Recommendation:** Record immutable storage key/version/generation and verified SHA-256/byte size in the inspection run. Re-read artifact metadata and storage identity under lock, verify the snapshot exactly, and fail closed if any binding changed.

**Regression test:** Replace/truncate/modify private storage after scan or inspection and prove readiness remains blocked. Also test dataset-version mismatch and stale scan/inspection records.

**Milestone 1 status:** Readiness snapshots now include artifact storage key, checksum, byte size, dataset-version ID, and inspection run artifact/version/verified-attempt timing. The assessment explicitly fails if the run is not bound to the exact artifact and dataset version. At assessment time it reopens the private object with a 20 MiB bound and fails closed on unavailable, size-mismatched or checksum-mismatched content. Live object replacement is covered by a source regression test, but was not executed in this environment.

### API-4 — Private artifact download is not exposed by the reviewed API

**Severity:** Low / architectural gap
**Confidence:** Confirmed for reviewed source

No artifact download view or public storage URL was found in the audited applications. `QuarantineStorage.url()` rejects public URLs, but the source does not show an authenticated internal download implementation.

**Recommendation:** If downloads are added, require active membership, API-key organization and scope, artifact-to-version tenant validation, authorization purpose, and malware-clean/human-approval state.

**Regression test:** Cross-tenant direct artifact ID, version ID, and signed/internal URL access must return 404/403 without disclosing existence.

### API-5 — API-key scope permission for an absent method requirement fails closed

**Severity:** Low
**Confidence:** Confirmed
**Affected file:** `backend/apps/authn/permissions.py:4-16`

Views without `required_scopes` and API-key requests return false, while session users pass. This is fail closed for API keys.

**Recommendation:** Retain explicit per-view scope maps and add a system check that rejects API-key-enabled views missing required scopes.

## 8. Audit transaction and failure handling

The working-tree change wraps policy evaluation in `@transaction.atomic` and adds a transaction rollback test for audit failure. The research-execution queue view now has `@transaction.atomic`, and the queue test verifies attempt/events roll back if audit persistence fails.

This is a meaningful improvement, but transaction rollback does not prevent future direct database mutation or add database-level append-only guarantees.

## 9. Areas that could not be verified

- PostgreSQL deployment roles, grants, triggers, RLS, and database-level append-only controls.
- Production object storage replacement semantics and backend consistency.
- Redis/Celery broker durability, worker queue isolation, Beat dispatch, and exact production queue routing.
- Worker crash timing and stale-worker behavior under PostgreSQL.
- Secrets and environment configuration were not inspected.
- Runtime external MCP/database integration does not exist in the reviewed source.
- No test suite or database migration was executed.
- Production audit log shipping, immutability, retention, or external attestation was not verified.

No database row-level security can be claimed from source review.

## 10. Security regression test matrix

| Area | Regression test |
|---|---|
| Cross-org read | Member/API key of org A cannot retrieve org B organization, dataset, version, artifact, evidence, claim, finding, readiness, lineage, passport, project, or execution. |
| Cross-org modification | Member/API key of org A cannot patch org B dataset/project/activity or create nested resources. |
| Cross-org deletion | Query and service deletion attempts across orgs are denied; retained resources remain. |
| Dataset version access | Direct version ID and mismatched dataset/version IDs return 404/403 for cross-org and cross-dataset requests. |
| Artifact download | Direct artifact IDs and storage keys cannot cross tenants; unauthenticated and insufficient-scope requests fail. |
| Evidence access | Cross-org evidence, claim/evidence links, and assessment records remain inaccessible. |
| Policy bypass | Queueing, transformation, future dispatch and MCP/tool operations deny when no authority decision exists. |
| Expired permissions | An active membership role or grant expiring during evaluation cannot authorize protected work. |
| Revoked permissions | Revocation concurrent with evaluation/queue/dispatch must invalidate the operation. |
| Unauthorized background execution | Celery tasks verify tenant, membership/worker identity, policy, approval, and pinned versions. |
| Audit failure | Policy decision, queued execution, approval, and audit event failures roll back atomically. |
| Concurrent permission changes | PostgreSQL tests cover membership removal, grant revocation, approval change, and policy version change during queue/dispatch. |
| Audit immutability | PostgreSQL queryset update/delete and SQL update/delete are denied for application roles. |
| Stale workers | Concurrent inspection and transformed execution workers fence stale completions and duplicate findings/events. |
| Storage replacement | Replacement, truncation, and mutation after snapshot/scan/inspection cannot produce a clean or ready result. |
| API-key scope | Missing, extra, revoked, expired, wrong-org, and wrong-method scope combinations are denied. |
| Approval replay | Approved records cannot be replayed for a changed proposal, purpose, version, or actor. |
| Duplicate execution | Repeated queue/delivery/acknowledge operations create or execute exactly one active attempt. |

## 11. Recommended remediation order

1. **P0:** Remove environment-file ignore negation and add secret scanning.
2. **P0:** Add database-level audit append-only controls and restrict audit mutations by role.
3. **P0:** Prevent research-execution queueing until policy and human approval are authoritatively evaluated and bound to the exact execution.
4. **P0:** Add inspection attempt/lease fencing and revalidate leases before findings/completion.
5. **P0:** Bind readiness and inspection provenance to immutable artifact/storage, version, checksum, and byte size.
6. **P1:** Serialize and snapshot policy/grant lifecycle evaluation and recheck at execution.
7. **P1:** Introduce explicit worker database identities and tenant context for all background tasks.
8. **P1:** Add PostgreSQL integration tests for cross-tenant access, revocation races, stale workers, audit immutability, and duplicate delivery.
9. **P2:** Add external audit attestations and signed policy/approval snapshots for high-integrity deployments.

## 12. Milestone 1 implementation and verification record

### Changed files

- `.gitignore`
- `backend/apps/intake/models.py`
- `backend/apps/inspection/inspectors.py`
- `backend/apps/inspection/models.py`
- `backend/apps/inspection/services.py`
- `backend/apps/inspection/views.py`
- `backend/apps/inspection/tests.py`
- `backend/apps/inspection/migrations/0004_finding_run_code_unique.py`
- `backend/apps/readiness/services.py`
- `backend/apps/readiness/tests.py`
- `backend/apps/policy/models.py`
- `backend/apps/policy/migrations/0005_accessgrant_research_action_choice.py`
- `backend/apps/research_execution/attempt_models.py`
- `backend/apps/research_execution/migrations/0003_executionattempt_policy_decision.py`
- `backend/apps/research_execution/services.py`
- `backend/apps/research_execution/queue_views.py`
- `backend/apps/research_execution/tests.py`
- `docs/security/SDIX_SECURITY_AUDIT.md`

No Codex-owned `backend/apps/transformations/` files were modified.

### Verification executed

- `git check-ignore --no-index -v -- .env backend/.env .env.example backend/.env.example` — passed: real environment files are ignored and example files remain trackable.
- Python compile check for the changed inspection, readiness, research-execution, policy and intake modules — passed.
- `git diff --check` — passed.

### Tests not executed or unverified

- Focused Django tests were not executed independently in this final verification pass because invoking Django would load environment/settings through the existing `.env` mechanism; `.env` and `backend/.env` were not to be inspected or read.
- PostgreSQL 16 concurrency, migration drift, audit-role permissions, SQL triggers, stale-worker reclamation, live object replacement, and test-database cleanup remain unverified.
- The source additions include focused tests for checksum mismatch, size mismatch, stale inspection completion, revoked research authorization, duplicate findings, and readiness object replacement; those tests require a safe disposable database before pass/fail claims are made.

## 13. Security acceptance checklist

| Criterion | Status |
|---|---|
| Real environment files are reliably ignored | **Verified source behavior**: filename-only `git check-ignore` confirms root and backend `.env` ignore rules; example files remain trackable. |
| Research execution cannot queue without valid authorization and approval | **Partially implemented**: queueing now requires an active non-auditor membership, exact pinned version, and active approved evidence-backed grant. A future-dispatch revalidation function exists, but no live dispatch path calls it and PostgreSQL/concurrency behavior is unverified. |
| Expired or superseded workers cannot write inspection results | **Partially implemented**: row-lock `started_at`/`attempt_count` fencing and finding uniqueness are in source. PostgreSQL concurrent-reclaim proof is not available. |
| Readiness is bound to exact verified artifact and dataset version | **Partially implemented**: storage key/checksum/size and inspection verified values are bound in source and live object bytes are re-read boundedly. Object-storage replacement and PostgreSQL behavior remain unverified. |
| Audit immutability has PostgreSQL enforcement design | **Implemented as design only**: roles, revoke/trigger/migration/rollback details are documented; no database role or migration was applied. |
| Regression tests cover authorization, concurrency and integrity failures | **Source coverage added; runtime not verified**: focused tests were added, but no Django/PostgreSQL test pass/fail result is claimed. |
