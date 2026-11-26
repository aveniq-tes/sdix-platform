# SDIX Platform

**Secure Data Intelligence & Exchange** — secure dataset intake, inspection, evidence, rights-aware governance, provenance, and controlled data exchange.

> Status: foundation stage. The architecture is being implemented incrementally. Do not treat planned features as implemented.

## Engineering principles

- Security and privacy by default.
- Backend is the source of truth.
- Tenant boundaries are enforced server-side.
- Uploaded files are untrusted input.
- Dataset versions are immutable.
- Evidence and audit records are append-oriented.
- Access to data is not blanket permission for every purpose.
- AI agents use approved, scoped tools—not unrestricted file or shell access.
- Findings, confidence, and verified causes remain distinct.
- Human review is required where the risk or evidence warrants it.

## Current milestone

Milestone 0: project scaffold and developer environment.

Milestone 1: organisation/tenant model and dataset registry.

Milestone 2: secure intake, quarantine, fingerprints, and immutable dataset versions.

Milestone 3: evidence registry and audit events.

Subsequent milestones: rights & policy enforcement, common inspection engine, agent execution governance, Trust Passport, and data exchange.

## Repository layout

```
backend/
  config/              Django project configuration
  apps/                Domain applications (added incrementally)
docs/
  architecture/
infrastructure/         Local development and deployment assets (added when needed)
```

## Local development

Requirements: Python 3.12+ (confirm compatibility with your environment), Git.

```bash
git clone https://github.com/deepmimi34-spec/sdix-platform.git
cd sdix-platform

python -m venv .venv
# Linux/macOS:
source .venv/bin/activate
# Windows PowerShell:
# .venv\Scripts\Activate.ps1

python -m pip install --upgrade pip
pip install -r requirements.txt

cp .env.example .env
python backend/manage.py check
python backend/manage.py runserver
```

The development server runs at http://127.0.0.1:8000/. The health endpoint is `/health/`.

SQLite is the default for local development. PostgreSQL configuration will be introduced as part of the database milestone. Never commit secrets, private datasets, uploads, or local databases.

## Quality checks

```bash
python backend/manage.py check
python backend/manage.py test
```

## Documentation

- [Architecture overview](docs/architecture/overview.md)
- [Engineering roadmap](docs/ROADMAP.md)

## Security reporting

Do not publish secrets, private data, or exploitable vulnerability details in public issues. Use a private reporting channel while the project's security contact is being established.
