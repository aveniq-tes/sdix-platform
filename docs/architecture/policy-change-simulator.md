# Policy-Change Simulator — Architecture v0.1

**Status:** Implemented and CI-verified (85 tests pass, 27 November 2026).

## Objective

Provide a safe preflight for changes to access grants. Administrators can estimate who would gain or lose access before creating a grant or revoking an existing one.

This is a dry-run, not an authorization operation and not a substitute for execution-time checks.

## Operations

### Proposed grant

Request fields: dataset, optional dataset_version, subject_user, action, purpose, evidence_item, optional starts_at and expires_at.

The proposed grant is evaluated hypothetically. It is not inserted into AccessGrant, is not approved, and does not create GrantEvent or PolicyDecision rows. A future effective date or expired proposal is not treated as active.

### Simulated revoke

Request fields: dataset, target_grant, optional dataset_version, optional subject_user (for an organisation-scoped grant, restrict impact to one active member).

Only active or scheduled grants are accepted. The target grant is excluded from the hypothetical policy state. The simulator does not append a revoked lifecycle event.

For a user grant, the simulator evaluates that user. For an organisation grant, it evaluates active members, up to 100, unless the request specifies one member.

## Comparison

For every evaluated subject and version, store current allowed/denied and reason, proposed allowed/denied and reason, and impact: access_added, access_removed, unchanged_allowed, or unchanged_denied.

Summary counts are counts of subject/version matrix rows, not unique users.

## Limits

- Maximum 100 organisation-grant members.
- Maximum 50 dataset versions.
- Maximum 1,000 matrix rows.
- Any truncation is indicated in the immutable snapshot.
- The simulator does not run external code or fetch data.

## API

- POST /api/v1/organizations/{organization_id}/policy-change-simulations/
- GET /api/v1/organizations/{organization_id}/policy-change-simulations/ (latest 50)
- GET /api/v1/policy-change-simulations/{simulation_id}/

Scopes: policy.change.simulate, policy.change.read. Only active organisation owners/admins can use these endpoints.

## Integrity

Each result is stored as an immutable JSON snapshot with canonical SHA-256 digest and an audit event. The snapshot records operation, dataset/action/purpose, target grant or proposal details, evaluated subject/version rows, impact summary, truncation flags and limitations.

## Important limitation

A proposed grant is modelled as if it will be created, approved, and active within its proposed effective period. The simulator does not check legal validity or determine whether the evidence is sufficient for an actual approval. Grant approval remains a separate, independently authorised workflow.
