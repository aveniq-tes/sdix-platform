# Tenant Isolation and Dataset Registry

## Scope
This document describes the current organization, membership, dataset, and version foundation in this repository. It is a code-backed status document, not a claim that the full target platform is complete.

## Tenant boundary
- Organisation is the tenant boundary.
- Access requires active Membership.
- Initial roles: owner, admin, member, auditor.
- Creator is assigned owner membership transactionally.
- UUID identifiers are used for tenant-owned entities.
- Foreign-tenant object requests return 404 to reduce enumeration.

## Initial permissions
| Role | Read | Create dataset | Edit metadata | Create version |
|---|---|---|---|
| Owner | Yes | Yes | Yes | Yes |
| Admin | Yes | Yes | Yes | Yes |
| Member | Yes | Yes | Yes | Yes |
| Auditor | Yes | No | No | No |

These are baseline roles. The `policy` application now provides purpose/action grants and default-deny policy evaluation, but policy enforcement is not yet integrated into every sensitive data operation. See the [rights and policy design](rights-policy.md) and the roadmap below.

## Dataset
Dataset represents a logical data asset with organisation ownership, descriptive metadata, status, tags, creator, and timestamps. Status does not mean verified, safe, lawful, or approved for a use.

## Dataset versions
Each version stores version number, label, description, optional SHA-256, byte size, record count, schema snapshot, and declared provenance. Versions are immutable through the model and API surface; corrections must create a new version. Model restrictions do not protect against privileged bulk SQL, so database-level enforcement and audit are future hardening.

## API routes
- GET/POST /api/v1/organizations/
- GET /api/v1/organizations/{organization_id}/members/
- GET/POST /api/v1/organizations/{organization_id}/datasets/
- GET/PATCH /api/v1/datasets/{dataset_id}/
- GET/POST /api/v1/datasets/{dataset_id}/versions/

Authentication is required. Tenant query filtering is server-side. Organization and creator fields cannot be supplied by clients when creating records.

## Current implementation boundaries
- Organization membership and server-side tenant filtering are implemented in the Django application. This repository does not demonstrate database row-level security; ORM/API filtering remains an application responsibility.
- Membership administration is limited; invitation and enterprise identity lifecycle workflows are not a complete implementation.
- `DatasetVersion` is immutable through its model/API surface, but this is not Git-like version control: branches, change sets, diffs, review requests, and controlled integration are not implemented.
- Secure intake and quarantine scanning exist in `apps.intake`; uploaded files are separate `Artifact` records and are not made safe or approved merely by being attached to a dataset.
- Append-oriented audit records and a default-deny policy evaluator exist. Database-level tamper evidence and consistent policy enforcement across all future protected operations remain work.
- Inspection, evidence, readiness, lineage, and Trust Passport capabilities are separate applications connected through version-bound records. Their existence does not imply a universal workflow orchestrator or production deployment validation.
- External database connectors, managed customer databases, and a customer data plane are not implemented by this registry foundation.

For the current application map and dependency-ordered backlog, see [ROADMAP.md](../ROADMAP.md). Related implementation notes: [secure intake](secure-intake.md), [inspection engine](inspection-engine.md), [evidence and claims](evidence-claims.md), [rights and policy](rights-policy.md), and [Trust Passport](trust-passport.md).


## Audit trail

Core organisation, dataset, metadata update, and dataset-version creation actions write append-only AuditEvent records in the same transaction as the operation. Events record actor, tenant, event name, resource type/id, timestamp, optional sanitized request correlation identifier, and allow-listed metadata. The service deliberately does not store uploaded content, field values, or request bodies. Audit reads are available to organisation owners, admins, and auditors; ordinary members are denied. Model-level update/delete restrictions are in place, but privileged database access can still alter records until database-level controls and tamper-evident storage are added.
