# SDIX Platform

Secure Data Intelligence & Exchange: secure dataset intake, inspection, evidence, rights-aware governance, provenance, and controlled exchange.

**Current status:** tenant registry, scoped API authentication, secure quarantine/scanning workflow, evidence/claim review, purpose-bound policy grants, structured inspection, Trust Passport foundations, administrator policy simulation, Dataset Readiness Assessment Engine, OpenLineage ingestion/mapping, official Python-client interoperability, lineage coverage intelligence, Trust Passport readiness/lineage integration, and policy-change impact simulator are committed. GitHub Actions verified 87 automated tests, Django checks, migration drift checks, and migrations on 27 November 2026; local Codespaces verification remains outstanding.

## Principles
- Security/privacy by default; tenant boundaries enforced server-side.
- Uploaded files are untrusted.
- Dataset versions are immutable.
- Evidence and audit records are append-oriented.
- Data access is not blanket permission for every purpose.
- AI agents use scoped tools, never unrestricted shell or file access.
- Distinguish findings, inference, confidence, verified causes, and uncertainty.
- Policy simulations are previews, not authorizations; re-check at execution time.

## Layout
- backend/config: Django project configuration
- backend/apps/organizations: organisations and memberships
- backend/apps/datasets: dataset registry and versioning
- backend/apps/audit: append-only audit records and tenant audit API
- backend/apps/intake: private quarantine upload endpoint (CSV/JSON/TXT)
- backend/apps/evidence: claim/evidence records and review assessment APIs
- backend/apps/policy: purpose-bound grants, approval/revocation, decisions, access preview, and policy-change preflight simulation
- backend/apps/authn: hashed scoped API keys, issuance, expiry, revocation
- backend/apps/inspection: bounded CSV/JSON inspection, findings and review API
- backend/apps/passport: versioned evidence-backed Trust Passport snapshots
- backend/apps/readiness: deterministic purpose-specific readiness assessment snapshots
- backend/apps/lineage: OpenLineage receiver, explicit dataset mapping, and coverage intelligence
- docs: architecture decisions, competitive research, and roadmap

## Development
Python 3.12+ recommended. Create and activate a virtual environment, install dependencies, copy .env.example to .env, then run:

    python backend/manage.py check
    python backend/manage.py makemigrations --check --dry-run
    python backend/manage.py migrate
    python backend/manage.py test apps.audit.tests apps.authn.tests apps.datasets.tests apps.evidence.tests apps.inspection.tests apps.intake.tests apps.passport.tests apps.policy.tests apps.readiness.tests -v 2
    python backend/manage.py runserver 0.0.0.0:8000

For background-task development, start Redis and the Celery worker in separate terminals:

    docker compose up -d redis
    celery -A config.celery:app worker --loglevel=INFO --concurrency=1 -Q inspections

See `docs/deployment/background-tasks.md` for configuration and reliability settings.

In another terminal, start ClamAV and scan quarantine:

    docker compose up -d clamav
    python backend/manage.py scan_quarantine --once

Lineage coverage report: GET /api/v1/organizations/{organization_id}/lineage/coverage/ (scope `lineage.read`).

Health endpoints: `/health/` and `/health/live/` are liveness checks; `/health/ready/` verifies database and cache connectivity and returns HTTP 503 if a dependency check fails. Evidence APIs: POST /api/v1/organizations/{organization_id}/claims/, POST /api/v1/claims/{claim_id}/evidence/, and POST /api/v1/claims/{claim_id}/assessments/. Claims/evidence are append-only; verified status requires a non-self human reviewer. Registry routes are documented in docs/architecture/tenant-and-registry.md. Policy grant, decision, policy simulation, and policy-change impact routes are documented in docs/architecture/rights-policy.md. Policy change preflight: POST /api/v1/organizations/{organization_id}/policy-change-simulations/ (scope policy.change.simulate) with operation=grant or revoke. It reports before/after access impact without creating grants or lifecycle events. GET the same endpoint for recent history and GET /api/v1/policy-change-simulations/{id}/ for an immutable result. Intake endpoint: POST /api/v1/datasets/{dataset_id}/uploads/ (multipart field: file). Accepted uploads remain private and quarantined until a ClamAV scan runs. No artifact download endpoint exists. Scanner tests mock the protocol; live ClamAV integration is not yet verified. Inspection runs are asynchronous (queued/running/completed/failed) and limited to 20 MiB / 25,000 records. Poll GET /api/v1/inspection-runs/{run_id}/ for status. Passport snapshots are organisation-only.

OpenLineage ingestion endpoint: POST /api/v1/lineage/ (API key scope: lineage.write; organisation-bound key) or POST /api/v1/organizations/{organization_id}/lineage/events/. Configure OpenLineage clients with this endpoint and SDIX Bearer API key. Facet values are not stored: SDIX stores facet names and SHA-256 summaries. Dataset mapping: POST /api/v1/organizations/{organization_id}/lineage/dataset-mappings/ (owner/admin; map namespace+name to an SDIX dataset/version). Query: GET /api/v1/datasets/{dataset_id}/lineage/. See docs/architecture/openlineage-integration.md.

Readiness API: POST /api/v1/datasets/{dataset_id}/versions/{version_id}/readiness-assessments/ with a purpose and optional bounded declared context. GET the same path for history; GET /api/v1/readiness-assessments/{assessment_id}/ for a snapshot. API-key scopes: readiness.create/read. Outcomes are eligible, eligible_with_conditions, requires_human_review, blocked, or insufficient_evidence. Assessment is not authorization.

Policy check: POST /api/v1/datasets/{dataset_id}/policy-checks/. Administrator policy simulation: POST /api/v1/datasets/{dataset_id}/policy-simulations/ with subject_user, action, purpose, and optional dataset_version. Simulation is audit-logged but does not create a PolicyDecision or grant access. Only owners/admins can simulate; API keys require policy.simulate.

Developer API keys are issued through POST /api/v1/organizations/{organization_id}/api-keys/ and returned once. Use Authorization: Bearer <token>. SQLite is development-only. PostgreSQL is required before production. Never commit secrets, local databases, private datasets, or uploaded content.


## Production deployment security

Review [`docs/deployment/production-security.md`](docs/deployment/production-security.md) and configure the environment using [`.env.production.example`](.env.production.example) before deploying. Production requires explicit host/origin configuration, HTTPS proxy validation, PostgreSQL, shared Redis, private persistent uploads, and a private scanner service. Run `python backend/manage.py check --deploy` as part of release validation.


## API abuse controls

DRF applies default request limits to anonymous clients, authenticated users, and API keys (per-key bucket). Configure with `SDIX_THROTTLE_ANON_RATE`, `SDIX_THROTTLE_USER_RATE`, and `SDIX_THROTTLE_API_KEY_RATE` (defaults: 30/min, 120/min, and 240/min). Requests exceeding a limit return HTTP 429. Authenticated API-key traffic is limited both by its owning user and by the individual key.

For production or multi-worker deployments, configure a shared Redis cache using `REDIS_URL`; without it, throttling uses process-local memory and limits are not shared across workers or instances. The current synchronous inspection endpoint remains a workload-risk area and should be moved to a managed queue before production-scale use.

## Private CMS access

The Django administration interface is not exposed at `/admin/`. It is mounted at
the configurable `SDIX_CMS_PATH` and uses `django-otp`'s OTP-enforcing admin site.
CMS authentication requires a staff account's password and a time-based one-time
password from an authenticator application. A normal authenticated session is not
sufficient to enter the CMS.

For production, set `SDIX_CMS_PATH` to a long, randomly generated URL path and keep
it in deployment secrets. The path is only a discovery deterrent; OTP verification,
staff authorization, HTTPS, and rate limiting are the actual controls.

After migrations, provision each CMS staff account from a trusted operator terminal:

```bash
python backend/manage.py migrate
python backend/manage.py setup_cms_totp --username <staff-username>
python backend/manage.py confirm_cms_totp --username <staff-username> --token <six-digit-code>
```

The setup command prints a one-time authenticator provisioning URI for that staff member. The confirmation command requires a valid current six-digit code before the device is marked active.
Treat it as a credential: do not paste it into tickets, source control, chat, or
shared logs. The user must add it to an authenticator app before using the CMS.
Accounts without a confirmed TOTP device cannot enter the CMS. Device replacement
must be handled as an audited operator recovery process; do not disable OTP as a
temporary workaround.
