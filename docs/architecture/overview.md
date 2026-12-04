# SDIX Architecture Overview

This overview is the repository's architecture entry point. The intended product direction and current-to-target architecture are in [`SDIX_ARCHITECTURE.md`](SDIX_ARCHITECTURE.md). Domain entities and ownership are mapped in [`DOMAIN_MODEL.md`](DOMAIN_MODEL.md); workflow truth is in [`TRUST_LOOP.md`](TRUST_LOOP.md); security boundaries are in [`SECURITY_AND_GOVERNANCE.md`](SECURITY_AND_GOVERNANCE.md); and governed AI remains a target described in [`AI_CONTROL_PLANE.md`](AI_CONTROL_PLANE.md).

## Evidence-based current state

SDIX is a Django and Django REST Framework modular monolith. PostgreSQL is selected when `DATABASE_URL` is supplied; otherwise settings fall back to SQLite. Redis/Celery support background work, and ClamAV is integrated through a scanner adapter. Current capabilities are split across the `organizations`, `authn`, `datasets`, `projects`, `intake`, `inspection`, `evidence`, `policy`, `readiness`, `passport`, `lineage`, `audit`, `research_activity`, `research_execution`, and `transformations` applications.

The implemented data trust path is private upload and quarantine, malware scan, bounded structured inspection, evidence and claim review, purpose-specific readiness assessment, and an organisation-visible Trust Passport snapshot. A first approved transformation stage now supports bounded CSV exact-duplicate removal: proposal, independent owner/admin approval, policy recheck, queued execution that creates a new immutable version with a quarantined output artifact, output scan/inspection, lineage, reassessment and Passport evidence. Its 14 focused tests passed on isolated SQLite; PostgreSQL and production deployment remain unverified. Research execution currently records plans, pinned snapshots, attempts, and queue state; it does not dispatch to an executor or run code.

## Architecture rules

- Keep a modular Django monolith until operational evidence justifies a service boundary.
- Treat the organization as the principal ownership boundary; every cross-tenant reference and query needs explicit authorization.
- Keep the SDIX control-plane database separate from customer databases. External connections and SDIX-managed databases are optional data-plane capabilities, neither is implemented yet.
- Preserve source artifacts and immutable dataset versions. Derived data must be a new version with evidence and lineage.
- Route authorization through shared authentication, membership, scoped API keys, and policy services. Re-check policy at the operation boundary.
- Keep AI recommendations untrusted and non-authorizing. Do not make models, tools, or a code executor available until the governance and isolation controls exist.
- Treat audit events as records of activity. A decision ledger explaining rationale and evidence is a separate future capability.
- Build new product domains on shared tenancy, policy, evidence, lineage, audit, workflow, storage, and API foundations rather than duplicating them.

## Existing architecture references

- [`tenant-and-registry.md`](tenant-and-registry.md): organizations, memberships, dataset registry, and versioning.
- [`secure-intake.md`](secure-intake.md): private intake and scanning.
- [`inspection-engine.md`](inspection-engine.md): inspection workflow and findings.
- [`evidence-claims.md`](evidence-claims.md): evidence and claim review.
- [`rights-policy.md`](rights-policy.md): grants and policy decisions.
- [`dataset-readiness-assessment.md`](dataset-readiness-assessment.md): purpose-specific assessment.
- [`trust-passport.md`](trust-passport.md): versioned passport snapshots.
- [`openlineage-integration.md`](openlineage-integration.md): lineage ingestion and mapping.
- [`agent-governance.md`](agent-governance.md) and [`../execution-control-plane.md`](../execution-control-plane.md): designs and explicit implementation boundaries.
- [`../research-execution-security-architecture.md`](../research-execution-security-architecture.md): untrusted code isolation target; execution is not enabled.

## Production posture

Production readiness is not established by a successful local PostgreSQL connection. It requires an explicitly identified non-production validation database, private durable object storage, shared cache/queue, isolated workers, secret management, deployment and rollback procedures, observability, incident handling, and security review. The ordered backlog and acceptance criteria are in [`ROADMAP.md`](ROADMAP.md).
