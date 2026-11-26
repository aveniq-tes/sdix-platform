# Tenant Isolation and Dataset Registry v0.1

## Scope
The first domain milestone creates organisations, memberships, datasets, and version records. File upload/storage are not part of this implementation.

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

These are baseline roles only. Purpose-based authorization will be implemented in the Policy Engine.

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

## Known gaps
Production authentication, membership invitations/management, upload quarantine, scanning, audit log, policy engine, throttling, database immutability, and CI are not implemented yet.


## Audit trail

Core organisation, dataset, metadata update, and dataset-version creation actions write append-only AuditEvent records in the same transaction as the operation. Events record actor, tenant, event name, resource type/id, timestamp, optional sanitized request correlation identifier, and allow-listed metadata. The service deliberately does not store uploaded content, field values, or request bodies. Audit reads are available to organisation owners, admins, and auditors; ordinary members are denied. Model-level update/delete restrictions are in place, but privileged database access can still alter records until database-level controls and tamper-evident storage are added.
