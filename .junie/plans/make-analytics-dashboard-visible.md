---
sessionId: session-261204-024508-xa25
---

# Requirements

### Overview & Goals
Deliver the first SDIX Security Assurance & Reliability Validation phase as evidence-backed tenant isolation for every API surface and mandatory TOTP MFA for both administrative interfaces. Verify relevant existing data-integrity and background-worker guarantees with failure-focused regression tests; fix only defects demonstrated in the scoped flows.

### Scope
- **In scope:** a route/method-level API permission matrix; tenant-scoped lookups and serializer input review across all API applications; session and API-key cross-organization tests; membership-removal and role-demotion cases; shared TOTP enrollment, verification, recovery, login gating, audit, throttling, and session invalidation; focused failure tests for existing inspection, intake, and transformation workers.
- **Out of scope:** replacing the identity provider, broad authorization-framework rewrites, PostgreSQL row-level security, production deployment or credential changes, and unrelated product-domain work. The current uncommitted request-size and serializer changes are existing user work and must be preserved, reviewed in context, and never overwritten.

### Acceptance Criteria
- `docs/security/api-permission-matrix.md` accounts for every method and route in all 15 API URL modules, including authentication mode, API-key scopes, organization and membership constraints, role rules, resource lookup behavior, and relevant serializer-controlled relationships.
- Regression tests show no unauthorized cross-organization read or mutation via session authentication or an API key; they include foreign IDs, wrong-organization keys, removed memberships, demoted roles, and denied scopes while confirming valid same-tenant requests still work.
- Mini Admin password login, Mini Admin Google OAuth, and Django Admin login cannot issue a fully authenticated cookie/session until a valid TOTP or unused recovery code is verified.
- Enrollment requires a successful confirmation challenge; TOTP secrets are encrypted at rest with a separately managed key, recovery codes are stored only as one-way digests and can be consumed once, and no secret/code is written to audit logs.
- MFA credential changes invalidate existing Mini Admin cookies and Django Admin sessions; login and MFA success/failure, enrollment, recovery, and reset events are audited and throttled.
- Existing worker/data-integrity regression suites exercise duplicate or stale delivery, lease fencing, retry/dead-letter and private-artifact provenance/reconciliation paths; any production storage, scanner, or broker claims remain explicitly unverified unless those integrations are exercised.

# Technical Design

### Current Implementation
- `backend/config/urls.py` mounts API routes from 15 modular Django applications: organizations, datasets, projects, research activity/execution, audit, intake, evidence, policy, inspection, passport, authn, readiness, lineage, and transformations.
- `backend/config/settings.py` configures `APIKeyAuthentication` and `SessionAuthentication` (plus debug-only Basic authentication), with default `IsAuthenticatedOrReadOnly` and `APIKeyScopePermission`. `backend/apps/authn/permissions.py` checks method-specific API-key scopes; endpoint views add their own organization, active-membership, and role checks. For example, `backend/apps/datasets/views.py` filters dataset and version lookups by active membership and API-key organization, then rejects auditor writes.
- There is no single current API permission matrix. A few tests cover cross-tenant behavior, including intake, evidence, policy, and transformation redrive, but the historical snapshot `docs/security/SDIX_SECURITY_AUDIT.md` is explicitly not a current security assessment.
- Mini Admin in `backend/apps/mini_admin/views.py` accepts password and Google OAuth authentication, and both paths currently issue the custom signed cookie in `backend/apps/mini_admin/auth.py`. Django Admin uses Django session authentication through `admin.site.urls`; `DjangoAdminSecurityMiddleware` in `backend/apps/mini_admin/middleware.py` supplies throttling, auditing, and idle/absolute expiry. No MFA model, TOTP implementation, or MFA dependency currently exists in `requirements.txt`.
- Existing reliability mechanisms include inspection outbox dispatch and stale-run recovery in `backend/apps/inspection/tasks.py`, intake scan tasks, and transformation outbox retries plus private-object reconciliation in `backend/apps/transformations/tasks.py` and its domain services. The current branch already has uncommitted bounded-JSON and request-body-limit changes in serializers and `backend/config`; those changes are outside this plan's ownership and must be preserved.

### Key Decisions
- Keep API authorization in the established per-domain view/service boundaries. Build the matrix from URL patterns, HTTP methods, permissions, scopes, querysets/object lookups, serializers, and mutating services; correct gaps at the narrowest applicable boundary rather than creating a parallel global authorization framework.
- Keep shared administrative MFA state and TOTP/recovery services in the existing `apps.mini_admin` security domain, with thin adapters for its signed-cookie flow and Django Admin's session flow; do not create a new Django app or replace current identity providers.
- Use TOTP with one-time recovery codes. Encrypt TOTP seeds with authenticated encryption and a deployment-managed key separate from `SECRET_KEY`; hash recovery codes; store enrollment as pending until confirmed; atomically reject reused TOTP timesteps/recovery codes. A short-lived pre-authentication session may hold only the account and entry-point needed for the challenge and must not grant admin access.
- Override the Django Admin login entry point before the `admin.site.urls` catch-all, preserving CSRF and existing admin permissions, and call Django's login/session rotation only after MFA succeeds. Mini Admin password and Google OAuth callbacks converge on the same challenge and issue its signed cookie only after MFA succeeds.
- Bind authenticated sessions to an MFA credential version. Compare that version on every protected admin request so enroll, reset, disable, or recovery invalidates prior sessions/cookies without changing ordinary API authentication.

### Proposed Changes
Create an auditable inventory first, then close tenant-boundary gaps in focused API groups and verify the existing Trust Loop worker guarantees. Implement shared factor persistence and operations once, then gate all three primary-auth entry points on the same verification/recovery service. Keep successful authentication contingent on required audit persistence, enforce throttling for password and second-factor attempts using the configured shared cache, and ensure no raw seed, OTP, recovery code, access cookie, or OAuth token enters logs or audit metadata.

### Data Models / Contracts
- `AdminMFADevice`: one administrative factor record per user with encrypted TOTP secret, pending/confirmed state, `confirmed_at`, last accepted TOTP timestep, and a monotonically increasing credential version.
- `AdminMFARecoveryCode`: one row per issued recovery code with a one-way digest and consumed timestamp; redemption is single-use and concurrency-safe.
- Shared service contract: `begin_enrollment(user)`, `confirm_enrollment(user, code)`, `verify_login_challenge(user, code)`, `consume_recovery_code(user, code)`, and audited `reset_or_disable(user, actor, reason)`. Raw seeds/codes are returned only for the one-time setup/backup display and never persisted or logged in plaintext.
- Pre-authentication state is short-lived and records the user, intended admin surface, and expiry only. It cannot authorize API or admin-page requests. Full authentication is established only after a factor succeeds.

### File Structure
- Add `docs/security/api-permission-matrix.md`; retain `docs/security/SDIX_SECURITY_AUDIT.md` as a historical snapshot rather than silently rewriting its old findings.
- Extend API authorization and tests in the existing `backend/apps/{organizations,datasets,projects,research_activity,research_execution,authn,audit,intake,evidence,policy,inspection,passport,readiness,lineage,transformations}` modules, especially their `urls.py`, `views.py`, serializers, permission/service code, and existing tests where a gap is confirmed.
- Add shared MFA persistence, migration, service, routes/views, templates, and focused tests under `backend/apps/mini_admin/`; adapt `backend/config/urls.py`, `backend/config/settings.py`, `backend/apps/mini_admin/auth.py`, `middleware.py`, `audit.py`, and `views.py` for the two admin login flows.
- Update `requirements.txt` and `docs/security/mini-admin.md` only for the reviewed TOTP/encryption dependencies, key provisioning/rotation, enrollment, recovery, and operational procedures.
- Exercise existing worker/data-integrity code and tests in `backend/apps/inspection/{services.py,tasks.py,tests.py}`, `backend/apps/intake/{tasks.py,test_scan_tasks.py}`, and `backend/apps/transformations/{services.py,tasks.py,tests.py}`; change implementation only when a reproducible defect is found.

### Architecture Diagram
```mermaid
graph LR
  Client[API client] --> Auth[Session or API key]
  Auth --> Scope[DRF permissions and scopes]
  Scope --> Tenant[Membership and organization scoping]
  Tenant --> Domain[Domain service and audit]
  Password[Mini Admin password] --> Gate[Shared MFA challenge]
  Google[Mini Admin Google OAuth] --> Gate
  Django[Django Admin login] --> Gate
  Gate --> Factor[Shared TOTP and recovery service]
  Factor --> Cookie[Mini Admin signed cookie]
  Factor --> Session[Django Admin session]
```

### Risks
- Existing user modifications overlap serializer and settings files named in this plan. Re-read the live diff before any implementation and merge only necessary changes; never reset, stage, or replace user work implicitly.
- TOTP secret encryption depends on stable, separately managed key material and an explicit rotation/recovery procedure. Database-only backups without the key cannot decrypt enrolled factors; key loss requires controlled MFA reset.
- MFA changes require a schema migration and careful rollout to avoid locking out existing administrators; define an enforced enrollment path and audited recovery before enabling mandatory challenges.
- Application queryset checks do not prove database-level tenant isolation. PostgreSQL concurrency behavior and real broker/storage/scanner integrations require dedicated environments; SQLite or mocks alone cannot establish production guarantees.

# Testing

### Validation Approach
- Build a route/method coverage checklist directly from all API URL modules and verify the matrix against view permissions, queryset/object lookups, serializer writable fields, service authorization, and API-key scope declarations.
- Use isolated test databases and separate organization fixtures. For each tenant-sensitive read/write operation, exercise active same-tenant access and foreign-resource denial with both session users and organization-bound API keys; assert response and unchanged persisted state/audit evidence.
- Cover membership removal, role demotion, revoked/expired/wrong-organization API keys, missing or insufficient scopes, nested foreign IDs, serializer attempts to reassign ownership, and permissible owner/admin/member/auditor behavior.
- Test TOTP RFC vectors/time windows, enrollment confirmation, replay and concurrent duplicate use, incorrect/expired challenges, throttling, one-time recovery, safe audit metadata, and key/configuration failure behavior.
- Exercise password and Google OAuth Mini Admin flows plus Django Admin login. Assert first-factor-only requests never receive an authenticated cookie/session, successful MFA rotates credentials, and credential version changes invalidate prior sessions in both surfaces.
- Run focused API and worker tests, Mini Admin/configuration tests, Django checks, and migration consistency checks. Run PostgreSQL-only concurrency tests only against a verified disposable PostgreSQL test database; separately identify unverified deployment integrations and preserve the current local diff.

# Delivery Steps

### ✓ Step 1: Create the API permission matrix and attack-case inventory
Every mounted API route and method has a documented authorization contract and a mapped regression test or an explicit identified gap.

- Add `docs/security/api-permission-matrix.md` covering all 15 application URL modules mounted by `backend/config/urls.py`.
- For each route/method, record authentication modes, `required_scopes`, permission classes, organization/API-key binding, active membership/role checks, queryset/object lookup scope, serializer-controlled IDs, and mutating service authorization.
- Map current tests to each contract and list uncovered cross-tenant, membership-change, and API-key cases without treating the historical security audit as current approval.
- Preserve and account for the existing uncommitted serializer/request-limit changes before proposing overlapping edits.

### ✓ Step 2: Close tenant-isolation gaps in core organization and project APIs
Organization, dataset, project, research-activity, and API-key endpoints reject unauthorized cross-organization access consistently.

- Audit and correct the confirmed gaps in `backend/apps/organizations`, `datasets`, `projects`, `research_activity`, `research_execution`, and `authn` views, serializers, nested lookups, and services.
- Constrain every resource lookup to the caller's active membership and, for API keys, the key's organization; enforce the existing role and scope policy at mutation time, not only in serializer validation.
- Add same-tenant success and foreign-tenant denial tests for session and API-key requests, including removed membership, demoted role, wrong organization, nested foreign IDs, and no-side-effect assertions.
- Retain the current bounded JSON/request-size validation changes and add authorization checks alongside them rather than replacing their serializer logic.

### ✓ Step 3: Close tenant-isolation gaps across Trust Loop and governance APIs
Intake, evidence, policy, inspection, readiness, Passport, lineage, audit, and transformation endpoints enforce consistent tenant and API-key boundaries.

- Trace list/detail/nested endpoint querysets and object lookups in `backend/apps/{intake,evidence,policy,inspection,readiness,passport,lineage,audit,transformations}` from the owning dataset/version/organization.
- Verify method-specific API-key scopes, foreign-resource response behavior, auditor read-only rules, and owner/admin actions such as grant lifecycle and transformation redrive.
- Add regression cases for session and API-key access across organizations, removed or downgraded memberships, and attempts to attach foreign evidence, artifacts, versions, or related records.
- Confirm denied operations create no domain mutation or misleading success audit event; preserve legitimate same-tenant workflows.

### ✓ Step 4: Validate Trust Loop worker and artifact failure boundaries
Existing outbox, lease-fencing, immutable-artifact, and reconciliation guarantees have executable failure-path evidence, with confirmed defects corrected narrowly.

- Extend focused tests for `inspection.tasks` and `inspection.services` covering duplicate delivery, stale lease completion, retry/dead-letter behavior, and recovery dispatch.
- Exercise intake scan task retries and transformation outbox publication/redrive, output-artifact binding, storage-ledger reconciliation, and failure after private storage writes.
- Use deterministic synchronization and transaction/failure injection for concurrency and rollback cases; run PostgreSQL-only tests on a disposable PostgreSQL test database.
- Record broker, scanner, object-storage, and worker-isolation checks that remain unverified rather than treating mocked tests as production evidence.

### ✓ Step 5: Add shared TOTP enrollment, verification, and recovery services
Both administrative interfaces can enroll and verify a single protected TOTP credential with one-time recovery codes.

- Add factor and recovery-code models plus an explicit migration under `backend/apps/mini_admin`; encrypt seeds with authenticated encryption and a deployment-managed key, and persist only one-way digests for recovery codes.
- Implement pending enrollment, QR/otpauth setup data, confirmation before activation, bounded TOTP time windows, atomic replay prevention, one-time recovery consumption, and audited reset/disable operations.
- Add a short-lived, non-authorizing pre-authentication challenge state and shared throttling for factor verification; never store factor codes or seed material in logs or audit metadata.
- Document secret-key provisioning/rotation and operator recovery in `docs/security/mini-admin.md`; add tests for encryption/configuration failures, audit rollback, enrollment and recovery state transitions.

### * Step 6: Gate both admin interfaces on MFA and prove session lifecycle
Mini Admin and Django Admin issue authenticated credentials only after MFA, and factor changes revoke previously issued admin sessions.

- Route Mini Admin password and Google OAuth success through the same MFA challenge before `issue_mini_admin_cookie()` can run.
- Add a Django Admin login adapter ahead of the `admin.site.urls` catch-all; preserve CSRF/admin permission behavior and establish the Django session only after a valid second factor.
- Bind Mini Admin cookies and Django Admin sessions to the MFA credential version; invalidate credentials after enrollment, reset, disable, recovery, or administrative account changes.
- Audit successful and failed primary/MFA authentication, enrollment, recovery, and reset; extend lockout tests and verify no full session/cookie is issued for failed, missing, expired, throttled, or first-factor-only challenges.
- Run the focused API, worker, Mini Admin, and configuration suites; run checks/migration drift validation and document exact SQLite versus disposable-PostgreSQL evidence and remaining production gates.