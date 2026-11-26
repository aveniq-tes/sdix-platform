# SDIX Platform

Secure Data Intelligence & Exchange: secure dataset intake, inspection, evidence, rights-aware governance, provenance, and controlled exchange.

**Current status:** tenant registry, audit trail, quarantine intake, evidence/claim review, and policy/grant foundations are committed remotely. They have not yet been runtime-verified; tests are authored but not yet executed.

## Principles
- Security/privacy by default; tenant boundaries enforced server-side.
- Uploaded files are untrusted.
- Dataset versions are immutable.
- Evidence and audit records are append-oriented.
- Data access is not blanket permission for every purpose.
- AI agents use scoped tools, never unrestricted shell or file access.
- Distinguish findings, inference, confidence, verified causes, and uncertainty.

## Layout
- backend/config: Django project configuration
- backend/apps/organizations: organisations and memberships
- backend/apps/datasets: dataset registry and versioning
- backend/apps/audit: append-only audit records and tenant audit API
- backend/apps/intake: private quarantine upload endpoint (CSV/JSON/TXT)
- backend/apps/evidence: claim/evidence records and review assessment APIs
- backend/apps/policy: purpose-bound grants, approval/revocation, default-deny decisions
- backend/apps/authn: hashed scoped API keys, issuance, expiry, revocation
- backend/apps/inspection: bounded CSV/JSON inspection, findings and review API
- backend/apps/passport: versioned evidence-backed Trust Passport snapshots
- docs: architecture decisions and roadmap

## Development
Python 3.12+ recommended. Create and activate a virtual environment, install dependencies, copy .env.example to .env, then run:

    python backend/manage.py check
    python backend/manage.py migrate
    python backend/manage.py test
    python backend/manage.py runserver

In another terminal, start ClamAV and scan quarantine:

    docker compose up -d clamav
    python backend/manage.py scan_quarantine --once

Health endpoint: /health/. Evidence APIs: POST /api/v1/organizations/{organization_id}/claims/, POST /api/v1/claims/{claim_id}/evidence/, and POST /api/v1/claims/{claim_id}/assessments/. Claims/evidence are append-only; verified status requires a non-self human reviewer. Registry routes are documented in docs/architecture/tenant-and-registry.md. Policy grant and decision routes are documented in docs/architecture/rights-policy.md. Intake endpoint: POST /api/v1/datasets/{dataset_id}/uploads/ (multipart field: file). Accepted uploads remain private and quarantined until a ClamAV scan runs. No artifact download endpoint exists. Scanner tests mock the protocol; live ClamAV integration is not yet verified.
Developer API keys are issued through POST /api/v1/organizations/{organization_id}/api-keys/ and returned once. Use Authorization: Bearer <token>. SQLite is development-only. PostgreSQL is required before production. Never commit secrets, local databases, private datasets, or uploaded content.
