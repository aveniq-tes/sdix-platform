# SDIX API Permission Matrix

## Purpose and review status

This is the current source-oriented inventory of the REST API mounted by
`backend/config/urls.py`. It covers all 16 included API applications and all
53 application URL patterns found in their `urls.py` modules. It is an
implementation inventory, not a claim that every boundary has passed a
complete penetration or concurrency test. The tests listed below are existing
regression suites; route-by-route cross-tenant coverage remains incomplete.

The documented baseline is the current working tree on
`feat/security-assurance-reliability`. The uncommitted bounded-JSON and
request-size changes were reviewed in place and are treated as existing work;
this document does not replace or reformat those changes.

## Common authentication and method behavior

- All route paths in the tables are relative to `/api/v1/`; prepend that prefix
  to obtain the full URL. The organizations module is included at
  `/api/v1/organizations/`, so its internal root route resolves there.
- Global DRF authentication is SDIX bearer API key, then session
  authentication, with Basic authentication added only when `DEBUG` is true.
  Session-authenticated unsafe methods retain DRF CSRF enforcement.
- Global permission defaults are `IsAuthenticatedOrReadOnly` and
  `APIKeyScopePermission`. Every route below except
  `/operations/inspections/` explicitly uses
  `[IsAuthenticated, APIKeyScopePermission]`; the exception uses
  `[IsAdminUser]`, as called out in its row.
- API keys are organization-bound. `APIKey.is_valid` requires an active user,
  a non-revoked, non-expired key, and a current active owner/admin membership
  in the key's organization. A demotion or membership deactivation therefore
  invalidates the key at authentication time. The key must also hold every
  method-specific scope declared by the endpoint.
- Generic GET views and API views with a GET handler also expose implicit
  `HEAD`; DRF exposes `OPTIONS`. Other methods not listed below are not
  implemented and return `405`. The permission checker looks up scopes by the
  exact HTTP method, so API-key `HEAD`/`OPTIONS` requests to scoped views are
  denied when no corresponding scope entry exists; session requests still
  follow the endpoint's normal permission checks.
- Unless a row says otherwise, API-key scope requirements apply only to API
  keys; session-authenticated requests are not required to carry a scope.
  “Active member” means a current active organization membership. Resource
  lookups should return `404` for inaccessible/foreign resources where the
  implementation uses tenant-scoped lookup.
- Default API throttles are anonymous, per-user, and per-API-key. Inspection
  run creation additionally uses the `inspection` scoped throttle.

## Route and method matrix

### Organizations — `apps/organizations`

| Route | Methods | API-key scope | Tenant, role, and lookup rules | Writable relationship inputs | Existing test coverage / gap |
|---|---|---|---|---|---|
| `/organizations/` | `GET`, `POST` | `GET: organizations.read`; API keys cannot `POST` because no POST scope is declared | `GET` lists only active memberships and limits API keys to their bound organization. `POST` creates an organization and an owner membership for the authenticated user; it is session-authenticated in practice because API-key scope validation denies the missing POST scope. | `OrganizationSerializer` accepts the organization name; slug, organization ID, role, and creator are not client-controlled. | `apps/organizations/tests.py`; no separate API-key organization-creation scope exists. |
| `/organizations/{organization_id}/members/` | `GET` | `GET: organizations.read` | Requires an active member of the path organization; API keys must match that organization. Only active membership rows are returned. | None; membership serialization is read-only. | `apps/organizations/tests.py`; membership-removal behavior should remain in the cross-route regression matrix. |

### Analytics — `apps/analytics`

| Route | Methods | API-key scope | Tenant, role, and lookup rules | Writable relationship inputs | Existing test coverage / gap |
|---|---|---|---|---|---|
| `/organizations/{organization_id}/analytics/intake/` | `GET` | Requires all: `analytics.read`, `datasets.read`, `inspection.read`, `readiness.read` | `resolve_analytics_organization()` requires an active membership for sessions and an exact key-organization match for API keys. Session membership roles, including auditor, may read the aggregate. The service filters every artifact, inspection, and readiness aggregate by the resolved organization and returns no raw records or identifiers. | Query filters only: `start`, `end`, `granularity`, `purpose`; unknown parameters and invalid ranges/choices are rejected. No IDs or mutations are accepted. | `apps/analytics/tests.py` covers foreign/inactive membership, key tenant mismatch, missing analytics/domain scopes, unauthenticated access, aggregate-only output, date filtering, and bounded query counts. |

### Datasets — `apps/datasets`

| Route | Methods | API-key scope | Tenant, role, and lookup rules | Writable relationship inputs | Existing test coverage / gap |
|---|---|---|---|---|---|
| `/organizations/{organization_id}/datasets/` | `GET`, `POST` | `GET: datasets.read`; `POST: datasets.write` | Requires an active membership in the path organization and matching key organization. Auditors may list but cannot create. Creation binds organization and creator server-side and records an audit event. | Dataset serializer does not accept an organization or creator ID. | `apps/datasets/tests.py` covers session and API-key foreign-organization/dataset cases, including same-user multiple organizations. |
| `/datasets/{pk}/` | `GET`, `PATCH` | `GET: datasets.read`; `PATCH: datasets.write` | Queryset is limited to resources in an active member organization and to the API key's organization. Auditors cannot patch. Only `GET` and `PATCH` are enabled. | No organization/creator relationship is writable; `name`, `description`, `status`, and bounded tags are writable. | `apps/datasets/tests.py` covers foreign IDs, removed membership, and auditor-demotion PATCH denial with persisted state unchanged. |
| `/datasets/{dataset_id}/versions/` | `GET`, `POST` | `GET: datasets.read`; `POST: datasets.write` | Dataset lookup requires active membership and matching API-key organization. Auditors cannot create versions. Version number is allocated under a parent-dataset lock; create and audit are atomic. | Dataset and creator are server-bound. Version metadata fields include checksum, size, record count, schema snapshot, and provenance declaration; JSON snapshot inputs use the existing bounded-field limits. | `apps/datasets/tests.py`; API behavior for user-supplied version provenance should be covered alongside artifact provenance. |

### Projects — `apps/projects`

| Route | Methods | API-key scope | Tenant, role, and lookup rules | Writable relationship inputs | Existing test coverage / gap |
|---|---|---|---|---|---|
| `/organizations/{organization_id}/projects/` | `GET`, `POST` | `GET: projects.read`; `POST: projects.write` | Requires active membership and matching API-key organization. Auditors cannot create; organization/creator are server-bound. | Project title, abstract, question, objectives, and status; organization is read-only. | `apps/projects/tests.py` covers session and API-key scope/tenant cases. `projects.read` and `projects.write` were added to `VALID_SCOPES` in this milestone. |
| `/projects/{pk}/` | `GET`, `PATCH` | `GET: projects.read`; `PATCH: projects.write` | Queryset filters active member organizations and API-key organization; update rechecks current active membership and rejects auditors. | Project content/status fields only; organization, creator, timestamps, and dataset count are read-only. | `apps/projects/tests.py` covers same-tenant key access, foreign-project hiding, missing write scope, membership removal, and auditor demotion. |
| `/projects/{project_id}/datasets/` | `GET`, `POST` | `GET: projects.read`; `POST: projects.write` | Project is tenant-filtered. Creation requires an active non-auditor membership and validates the version belongs to the project's organization; duplicate links are rejected. | `dataset_version_id` is the only resource relationship input; purpose is writable. | `apps/projects/tests.py` covers session and API-key foreign-version rejection with no link created. |

### Research activity and reproducibility — `apps/research_activity`

| Route | Methods | API-key scope | Tenant, role, and lookup rules | Writable relationship inputs | Existing test coverage / gap |
|---|---|---|---|---|---|
| `/projects/{project_id}/activities/` | `GET`, `POST` | `GET: projects.read`; `POST: projects.write` | Project lookup requires active membership and key organization. Creation rejects auditors; optional dataset version must be linked to the project, inspection must be completed and match the version, and superseded activity must belong to the same project/type. | `dataset_version_id`, `inspection_run_id`, and `supersedes_id` are validated against the project; `project` and recorder are server-bound. Structured details use bounded JSON validation. | `apps/research_activity/tests.py` covers same-tenant key reads/writes, foreign project denial, membership removal, and auditor demotion. |
| `/projects/{project_id}/activities/{pk}/` | `GET` | `GET: projects.read` | Activity lookup is constrained to an accessible project and active organization membership; API key must match. | None; detail is read-only. | `apps/research_activity/tests.py`; tenant-specific detail route coverage should be expanded with the shared API matrix tests. |
| `/projects/{project_id}/snapshots/` | `GET`, `POST` | `GET: projects.read`; `POST: projects.write` | Requires active project membership; API key must match project organization. Creation rejects missing membership and auditors, serializes sequence allocation with a project row lock, and records an audit event. | POST accepts no client-selected project, dataset, or manifest relationships; project manifest is built server-side. | `apps/research_activity/test_reproducibility.py`; snapshots share the now-valid `projects.*` scopes, but key-specific route coverage remains open. |
| `/projects/{project_id}/snapshots/{snapshot_id}/` | `GET` | `GET: projects.read` | Snapshot is looked up only under the accessible project and active membership; API key is organization-bound. | None; returned manifest is read-only. | `apps/research_activity/test_reproducibility.py`; test that foreign project/snapshot IDs do not expose manifest data. |

### Research execution — `apps/research_execution`

| Route | Methods | API-key scope | Tenant, role, and lookup rules | Writable relationship inputs | Existing test coverage / gap |
|---|---|---|---|---|---|
| `/projects/{project_id}/execution-environments/` | `GET`, `POST` | `GET: projects.read`; `POST: projects.write` | Project must be accessible to an active member and match API-key organization. Creation rejects auditors and binds organization/creator from the project. | Environment profile fields and bounded dependency/hardware/environment-name JSON; organization/creator are server-bound. | `apps/research_execution/test_tenant_api.py` covers key listing/creation, foreign project denial, membership removal, and auditor demotion. |
| `/projects/{project_id}/executions/` | `GET`, `POST` | `GET: projects.read`; `POST: projects.write` | Reads are project-scoped. Creation rejects auditors and resolves snapshot within the project and environment within its organization; request actor/project are server-bound. | `snapshot_id`, `environment_id`, entrypoint, and bounded parameters; serializer derives snapshot/environment digests and requester. | `apps/research_execution/tests.py` covers planning; `test_tenant_api.py` covers key listing and foreign project denial. Nested foreign snapshot/environment IDs remain an explicit gap. |
| `/projects/{project_id}/executions/{pk}/` | `GET` | `GET: projects.read` | Execution lookup is limited to the accessible project; API key organization is enforced by project lookup. | None; detail is read-only. | `apps/research_execution/tests.py`; foreign execution detail IDs should be included in route-level tests. |
| `/projects/{project_id}/executions/{execution_id}/queue/` | `POST` | `POST: projects.write` | Requires active non-auditor membership, project/key organization match, and execution belonging to that project. Service revalidates policy and records the intended queue state; response explicitly reports `not_dispatched`. | Purpose is a choice constrained to known policy purposes; execution/project are path-scoped. | `apps/research_execution/tests.py`; queue authorization tests exist, but API-key queue/scope cases remain untested and execution remains undispatched. |

### Audit — `apps/audit`

| Route | Methods | API-key scope | Tenant, role, and lookup rules | Writable relationship inputs | Existing test coverage / gap |
|---|---|---|---|---|---|
| `/organizations/{organization_id}/audit-events/` | `GET` | `GET: audit.read` | Requires active owner/admin/auditor membership and, for keys, exact organization match. Results are filtered by organization. | None; all audit serializer fields are read-only. | `apps/audit/tests.py` and `apps/authn/tests.py` include privileged membership, foreign-key organization, and missing-scope cases. |

### Analytics — `apps.analytics`

| Route | Methods | API-key scope | Tenant, role, and lookup rules | Writable relationship inputs | Existing test coverage / gap |
|---|---|---|---|---|---|
| `/organizations/{organization_id}/analytics/intake/` | `GET` | `GET: analytics.read + datasets.read + inspection.read + readiness.read` | Requires active membership and exact API-key organization match. Server aggregates only within the resolved organization; unknown/foreign organizations are hidden with `404`. The report contains bounded aggregate metadata, not record-level identifiers or payloads. | Date range, granularity, and declared purpose query filters only; no resource relationship is writable. | `apps.analytics.tests` covers metric calculations, purpose filtering, key scopes, tenant isolation, bounded query counts, cache behavior, and the manager-only page. PostgreSQL execution still requires an approved disposable test database. |

### Intake — `apps/intake`

| Route | Methods | API-key scope | Tenant, role, and lookup rules | Writable relationship inputs | Existing test coverage / gap |
|---|---|---|---|---|---|
| `/datasets/{dataset_id}/uploads/` | `POST` | `POST: uploads.create` | Dataset lookup requires active membership and matching key organization; auditors are denied. Upload is validated, hashed, versioned, stored in private quarantine, and queued for scanning through a durable reservation/outbox flow. Membership is rechecked while reserving the upload. | Multipart `file` only; dataset ID is path-bound, filename is normalized, and version/artifact/actor are server-bound. | `apps/intake/tests.py`, `test_private_storage.py`, `test_upload_reservations.py`, `test_scan_tasks.py`, and reconciliation tests cover upload and worker paths; tenant/API-key coverage is not exhaustive across every failure path. |

### Evidence and claims — `apps/evidence`

| Route | Methods | API-key scope | Tenant, role, and lookup rules | Writable relationship inputs | Existing test coverage / gap |
|---|---|---|---|---|---|
| `/organizations/{organization_id}/claims/` | `GET`, `POST` | `GET: claims.read`; `POST: claims.write` | Requires active membership and matching key organization. Writes are limited to owner/admin/member; auditors are read-only. | Optional dataset/version IDs must resolve to the organization and match each other; organization/creator are server-bound. | `apps/evidence/tests.py` includes foreign-organization/resource cases; add broader session and API-key matrix coverage per method. |
| `/claims/{pk}/` | `GET` | `GET: claims.read` | Claim queryset requires active membership in its organization and API-key organization. | None; detail fields are read-only. | `apps/evidence/tests.py`; foreign claim IDs should remain a shared negative case. |
| `/claims/{claim_id}/evidence/` | `GET`, `POST` | `GET: claims.read`; `POST: evidence.write` | Parent claim is tenant-scoped. Writes require owner/admin/member. Evidence must match claim organization and any claim dataset/version scope. | Dataset/version IDs are checked for same organization, same dataset, and claim compatibility; evidence organization and creator are server-bound. Metadata is bounded JSON; source references must be credential-free HTTPS URLs. | `apps/evidence/tests.py` exercises foreign-resource rejection and evidence workflows; concurrency/membership changes need cross-route coverage. |
| `/claims/{claim_id}/assessments/` | `GET`, `POST` | `GET: claims.read`; `POST: reviews.write` | Parent claim is tenant-scoped. Writes permit owner/admin/auditor reviewer roles. A declarant cannot verify their own claim; verified claims require evidence and human method. | No client-supplied claim/reviewer IDs; parent and reviewer are server-bound. | `apps/evidence/tests.py`; explicitly test role changes and self-review denial across statuses. |

### Policy and grant governance — `apps/policy`

| Route | Methods | API-key scope | Tenant, role, and lookup rules | Writable relationship inputs | Existing test coverage / gap |
|---|---|---|---|---|---|
| `/organizations/{organization_id}/grants/` | `GET`, `POST` | `GET: grants.read`; `POST: grants.manage` | Requires active owner/admin/auditor membership and matching key organization to list. Creation is owner/admin only; audited service performs scope locking, validation, and atomic audit. | Dataset/version, subject user or organization, action/purpose, evidence, basis, dates; serializer enforces organization/dataset/version/evidence consistency and exactly one grantee. | `apps/policy/tests.py` covers service lifecycle, API-key foreign organization and scope cases; session cross-tenant mutation should be included in the unified matrix. |
| `/grants/{grant_id}/events/` | `GET`, `POST` | `GET: grants.read`; `POST: grants.manage` | Grant lookup requires active privileged membership and key organization. Event creation is owner/admin only and uses the audited lifecycle service; grantor cannot approve/reject their own grant. | Event type and reason only; grant and actor are path/request bound. | `apps/policy/tests.py` covers grant lifecycle, service audit atomicity, and API-key foreign grant IDs. |
| `/datasets/{dataset_id}/policy-checks/` | `POST` | `POST: policy.check` | Intentional policy-query exception: an authenticated external user may ask whether a dataset action is allowed, so session users need not belong to the dataset organization. The response is a policy decision, not dataset content, and the decision is audited in the dataset organization. API keys remain limited to their bound organization. | Action, purpose, optional version; serializer checks version belongs to the selected dataset. | `apps/policy/tests.py` covers external-grantee allowed/denied evaluations, decision output, and audit recording; API-key foreign-organization denial is also covered. |
| `/datasets/{dataset_id}/policy-simulations/` | `POST` | `POST: policy.simulate` | Active membership is required through `get_dataset()`; additionally requires active owner/admin membership. API keys are organization-bound. | Active subject user, action, purpose, optional version; version must belong to dataset. | `apps/policy/tests.py` covers API-key foreign datasets; `change_tests.py` has owner/admin role coverage. |
| `/organizations/{organization_id}/policy-change-simulations/` | `GET`, `POST` | `GET: policy.change.read`; `POST: policy.change.simulate` | Requires active owner/admin and matching key organization; simulations are organization-filtered and writes are audited. | Dataset/version, optional target grant/subject/evidence/action/purpose/dates; serializer validates tenant, dataset, grant scope, subject, evidence, and time relationships. | `apps/policy/change_tests.py` covers role and cross-tenant grant rejection; API-key cases should be maintained with matrix tests. |
| `/policy-change-simulations/{pk}/` | `GET` | `GET: policy.change.read` | Queryset requires active owner/admin membership and matching key organization. | None; report fields are read-only. | `apps/policy/change_tests.py`; ensure revoked membership/role no longer exposes prior simulations. |

### Inspection — `apps/inspection`

| Route | Methods | API-key scope | Tenant, role, and lookup rules | Writable relationship inputs | Existing test coverage / gap |
|---|---|---|---|---|---|
| `/operations/inspections/` | `GET` | No scope declared | Uses `[SessionAuthentication, IsAdminUser]`, with no organization filter. Returns aggregate queue/worker/outbox status, not dataset/event payloads. API-key authentication is intentionally not accepted. | None; operational snapshot is read-only. | `apps/inspection/test_operations.py` covers staff/non-staff behavior, aggregate response, and API-key rejection. |
| `/datasets/{dataset_id}/versions/{version_id}/inspection-runs/` | `GET`, `POST` | `GET: inspection.read`; `POST: inspection.run` | Dataset requires active membership and matching key organization; version must belong to dataset. Reads are version-scoped. Writes allow owner/admin/member, deny auditors, require a clean artifact, and create an audited run/outbox event. | Dataset/version path IDs only; artifact is selected server-side and bound to the run. | `apps/inspection/tests.py` and migration/task tests cover tenant, artifact, lease, and worker cases; API-key and role-change matrix coverage remains incomplete. |
| `/inspection-runs/{pk}/` | `GET` | `GET: inspection.read` | Run lookup requires active membership and key organization. | None; serializer is read-only. | `apps/inspection/tests.py`; foreign run identifiers should be tested for both sessions and keys. |
| `/inspection-runs/{run_id}/findings/` | `GET` | `GET: findings.read` | Parent run lookup is active-member and key-organization scoped. | None; findings are read-only. | `apps/inspection/tests.py`; coverage is primarily domain and worker-oriented. |
| `/findings/{finding_id}/reviews/` | `GET`, `POST` | `GET: findings.read`; `POST: findings.review` | Finding lookup is constrained through its run organization and active membership; key organization is applied. An active session-authenticated auditor may submit a review as an explicit review action; this is the agreed auditor exception, not general inspection write access. API-key callers must meet the API-key owner/admin validity rule and hold the review scope. | Status and rationale; finding and reviewer are server-bound. | `apps/inspection/tests.py` covers an active auditor submitting a review and append-only behavior; membership removal and demotion cases remain to be included in the broader matrix suite. |

### Trust Passport — `apps/passport`

| Route | Methods | API-key scope | Tenant, role, and lookup rules | Writable relationship inputs | Existing test coverage / gap |
|---|---|---|---|---|---|
| `/datasets/{dataset_id}/versions/{version_id}/passports/` | `GET`, `POST` | `GET: passports.read`; `POST: passports.create` | Dataset requires active membership and matching key organization; version must belong to dataset. Snapshot generation is owner/admin only. | No client-controlled Passport content, dataset, version, or actor; service derives snapshot from version/evidence. | `apps/passport/tests.py` covers provenance and tenant behavior; add full session/key role cases for both methods. |
| `/passports/{pk}/` | `GET` | `GET: passports.read` | Snapshot lookup requires active membership and matching API-key organization. | None; snapshot is read-only. | `apps/passport/tests.py`; include foreign IDs and membership revocation in shared checks. |

### API-key management — `apps/authn`

| Route | Methods | API-key scope | Tenant, role, and lookup rules | Writable relationship inputs | Existing test coverage / gap |
|---|---|---|---|---|---|
| `/organizations/{organization_id}/api-keys/` | `GET`, `POST` | API keys explicitly disallowed | Session-authenticated active owner/admin only; list is organization-scoped. Creation validates allowed scopes, expiry, and one-time token display; API keys cannot manage/create keys. | Name, allowed scope list (max 12), expiry; organization/user are server-bound. | `apps/authn/tests.py` covers one-time secret, owner/admin access, read/write scopes, expiry, revocation, inactive membership, and role demotion. |
| `/api-keys/{key_id}/revoke/` | `POST` | API keys explicitly disallowed | Session-authenticated active owner/admin in the key's organization; foreign key lookup returns not found. Revocation is permanent and audited. | Key ID path only; no token or scope updates. | `apps/authn/tests.py`; explicitly retain foreign-key and audit-failure assertions. |

### Readiness — `apps/readiness`

| Route | Methods | API-key scope | Tenant, role, and lookup rules | Writable relationship inputs | Existing test coverage / gap |
|---|---|---|---|---|---|
| `/datasets/{dataset_id}/versions/{version_id}/readiness-assessments/` | `GET`, `POST` | `GET: readiness.read`; `POST: readiness.create` | Version lookup requires active membership and matching key organization. Auditors cannot create. Only owner/admin may assess on behalf of another active organization member. | Purpose, optional active `subject_user`, bounded/allowlisted declared context; dataset/version are path-bound. | `apps/readiness/tests.py` covers provenance, role and tenant behavior; include removed membership and wrong-organization key for both methods. |
| `/readiness-assessments/{pk}/` | `GET` | `GET: readiness.read` | Assessment lookup is scoped to active organization membership and key organization. | None; assessment data is read-only. | `apps/readiness/tests.py`; revoked membership and foreign assessment IDs should be in shared coverage. |

### Lineage — `apps/lineage`

| Route | Methods | API-key scope | Tenant, role, and lookup rules | Writable relationship inputs | Existing test coverage / gap |
|---|---|---|---|---|---|
| `/lineage` | `GET`, `POST` | `GET: lineage.read`; `POST: lineage.write` | For API keys, organization is the key's organization. Sessions must provide an active organization through `X-SDIX-Organization-ID`. Session POST rejects auditors; API keys remain owner/admin-bound by API-key validity. | OpenLineage event payload; bounded JSON parser, capped event/input/output collections, facet digests; no SDIX dataset IDs are accepted here. | `apps/lineage/tests.py` and `official_client_tests.py` cover ingestion and parser cases; add explicit session/API-key tenant and membership-demotion tests. |
| `/lineage/` | `GET`, `POST` | `GET: lineage.read`; `POST: lineage.write` | Alias to the same event-list/ingestion view and controls as `/lineage`. | Same as `/lineage`. | Same as `/lineage`; both aliases should remain equivalent. |
| `/organizations/{organization_id}/lineage/events/` | `GET`, `POST` | `GET: lineage.read`; `POST: lineage.write` | Same view, with organization ID path-bound; session must be an active member and API key must match. Session POST rejects auditors. | Same OpenLineage payload; event is associated with resolved organization server-side. | `apps/lineage/tests.py`; confirm exact route alias coverage. |
| `/organizations/{organization_id}/lineage/dataset-mappings/` | `GET`, `POST` | `GET: lineage.read`; `POST: lineage.map` | Requires active owner/admin membership via `get_org`; API key is organization-bound. Only an observed external node in that organization can be mapped. | Dataset/version IDs are resolved globally by serializer fields but explicitly validated to belong to the selected organization and dataset; mapping history and audit are recorded. | `apps/lineage/tests.py` covers mapping foreign-resource validation; add role demotion and API-key scope cases. |
| `/organizations/{organization_id}/lineage/coverage/` | `GET` | `GET: lineage.read` | Organization resolved from active session membership or key organization; API-key validity requires owner/admin. Aggregations are organization-filtered. | None; report is read-only and bounded in returned detail lists. | `apps/lineage/tests.py`; add foreign organization and removed-membership cases. |
| `/datasets/{dataset_id}/lineage/` | `GET` | `GET: lineage.read` | Dataset lookup requires active membership and matching key organization; optional `version_id` filters mapped observations. | Optional version query parameter is constrained by mapped node results. | `apps/lineage/tests.py` includes foreign mapping cases; test unknown/foreign version behavior. |

### Transformations — `apps/transformations`

| Route | Methods | API-key scope | Tenant, role, and lookup rules | Writable relationship inputs | Existing test coverage / gap |
|---|---|---|---|---|---|
| `/datasets/{dataset_id}/versions/{version_id}/transformations/` | `GET`, `POST` | `GET: transformations.read`; `POST: transformations.write` | Dataset lookup requires active membership and matching key organization; version is bound to dataset. Creation rejects auditors and requires a completed inspection for the exact version, in-scope findings, and same-tenant evidence. | Inspection, finding IDs, evidence IDs, operation, bounded parameters/target scope, purpose; view and service validate each ID against dataset/version and proposal constraints. | `apps/transformations/tests.py` covers proposal/tenant/lifecycle flows; API-key route coverage should be expanded. |
| `/transformations/{proposal_id}/` | `GET` | `GET: transformations.read` | Proposal is scoped by active organization membership and API-key organization. | None; proposal detail is read-only. | `apps/transformations/tests.py`; include foreign proposal IDs. |
| `/transformations/{proposal_id}/decision/` | `POST` | `POST: transformations.approve` | Proposal is tenant-scoped; only active organization owner/admin can decide. Service enforces lifecycle and approval binding/self-approval rules. | Decision and non-empty rationale only; proposal/actor are path/request bound. | `apps/transformations/tests.py` covers approval behavior; add removed/demoted approver and API-key scope cases. |
| `/transformations/{proposal_id}/executions/` | `POST` | `POST: transformations.execute` | Proposal is tenant-scoped; active non-auditor membership required. Service re-evaluates policy and queues only an authorized proposal. | No foreign resource IDs; proposal and actor are server-bound. | `apps/transformations/tests.py` covers policy/worker lifecycle; include API-key denied-scope and membership-change cases. |
| `/transformation-executions/{execution_id}/` | `GET` | `GET: transformations.read` | Execution lookup requires active membership through proposal organization and matching key organization. | None; execution metadata is read-only. | `apps/transformations/tests.py`; assert foreign execution IDs do not expose state/artifact references. |
| `/transformation-executions/{execution_id}/verify/` | `POST` | `POST: transformations.verify` | Execution is tenant-scoped; only active owner/admin can finalize verification. Service binds verification to exact output artifact/version/inspection evidence. | No caller-selected artifact IDs; execution, output artifact, readiness, and Passport are service-bound. | `apps/transformations/tests.py` covers artifact provenance and verification; retain exact artifact substitution and role-demotion cases. |
| `/transformation-outbox-events/{event_id}/redrive/` | `POST` | `POST: transformations.redrive` | Event lookup requires active membership and matching key organization; only owner/admin can redrive. Service rechecks eligibility under locking and audits the request. | Required non-empty reason only; event and actor are bound server-side. | `apps/transformations/tests.py` covers API redrive, organization/role and duplicate cases; add explicit denied API-key scope test. |

## Confirmed gaps and prioritized test inventory

The following implementation gaps were closed in this work stage:

- `InspectionOperationsView` now accepts Django session authentication only;
  API-key access is covered by a regression test.
- The finding-review policy is clarified: active auditors may submit a finding
  review, and that narrow exception is covered by a regression test.

Remaining coverage gaps are not claims about production exploitation or
database-level isolation:

1. **Matrix-wide regression coverage:** existing per-app tests include useful
   cross-tenant, API-key scope, role, and provenance cases, but do not yet
   provide a route-by-route proof of both session and API-key behavior. Build
   data-driven cases from this document and assert denied mutations leave
   database and audit state unchanged. Include foreign nested IDs, missing
   scopes, wrong-organization keys, removed memberships, and demoted roles.

`projects.read` and `projects.write` are included in
`apps/authn/serializers.py:VALID_SCOPES`; project and research-activity API
tests exercise those scopes. The serializer allowlist regression was run
against the prior registry and failed because both scopes were absent; it
passes with the corrected registry. The uncommitted serializer changes for
bounded JSON and request limits remain preserved.

The relevant existing suites are `apps/organizations/tests.py`,
`apps/datasets/tests.py`, `apps/projects/tests.py`,
`apps/research_activity/tests.py`,
`apps/research_activity/test_reproducibility.py`,
`apps/research_execution/tests.py`, `apps/authn/tests.py`,
`apps/audit/tests.py`, the `apps/intake/test_*.py` suites,
`apps/evidence/tests.py`, `apps/policy/tests.py`,
`apps/policy/change_tests.py`, `apps/inspection/tests.py`,
`apps/inspection/test_operations.py`, `apps/passport/tests.py`,
`apps/readiness/tests.py`, `apps/lineage/tests.py`, and
`apps/transformations/tests.py`, and `apps/analytics/tests.py`.

## Scope boundary

The matrix covers the 16 API modules mounted under `/api/v1/`. Mini Admin,
Django Admin, health checks, and worker/task entry points are not API routes in
this matrix; their authentication and reliability controls are covered by the
corresponding security and worker test workstreams. Application queryset checks
do not establish PostgreSQL row-level isolation. PostgreSQL concurrency,
storage, scanner, broker, and worker deployment behavior must be validated
separately against the approved disposable or production-like environments.