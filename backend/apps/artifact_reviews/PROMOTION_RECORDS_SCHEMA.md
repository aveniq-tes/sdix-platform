# Artifact Promotion Records — Schema Proposal

This is a schema and implementation contract only. It intentionally does not create a
Django model or migration until the current application model and migration graph can
be inspected and edited safely.

## Proposed record

`ArtifactPromotion`

- UUID primary key
- organization (protected FK)
- artifact review (protected FK)
- requester (protected user FK)
- destination type: project or dataset
- destination UUID (resolved and authorization-checked by the service)
- idempotency key (max 128 chars)
- persisted manifest SHA-256 (64 lowercase hex characters)
- status: requested, copying, storage_verified, registered_private, failed,
  integrity_failed, cancelled
- sanitized failure code (never raw exception, filesystem path, or object-store key)
- attempt counter
- created / updated / completed timestamps

## Constraints and indexes

- Unique (organization, idempotency key)
- Queue index: (organization, status, created_at)
- Lookup index: (review, destination type, destination UUID)
- Application validation requires review organization and digest to match the record.
- Destination UUID is deliberately not a generic foreign key: destination resolution
  must use an explicit type-specific service and enforce organization ownership.

## Transaction and storage design

Storage operations cannot be held inside a long database transaction. Create a durable
request record and an outbox/task marker in a short transaction; workers claim with
leases; copy and verify; then finalize in a second transaction. A crash between storage
and database commit must be reconciled. The destination is private and inaccessible
until finalization.

## State transition policy

- requested -> copying
- copying -> storage_verified | failed | integrity_failed
- storage_verified -> registered_private | failed
- failed -> copying (retry only after bounded retry policy and operator-safe checks)
- requested -> cancelled
- No transition out of registered_private, integrity_failed, or cancelled.

Every transition must append an audit event. Transition logic must lock the record and
reject illegal state changes. A database constraint alone cannot encode every valid
transition; service logic and tests are required.

## Implementation checklist

1. Inspect current ArtifactReview model, organization model, audit-event schema,
   migration graph, API-key permissions, and CI discovery.
2. Add model and migration with short (<=30 character) index/constraint names.
3. Add state transition service with transaction/row-lock tests.
4. Add idempotent request API with organization and destination authorization.
5. Add outbox/worker integration and recovery tests.
6. Implement a private-storage adapter with streaming integrity verification.
7. Only then implement promotion registration to projects/datasets.

## Test cases

- organization mismatch, review digest mismatch, invalid digest, blank key;
- idempotency collision and retry with same/different tuple;
- invalid transitions and terminal-state protection;
- stale lease recovery and duplicate worker claims;
- concurrency (one promotion per idempotency tuple);
- destination authorization and cross-tenant attempts;
- failures at each storage and DB boundary;
- private-by-default visibility and no source quarantine mutation;
- sanitized audit/error records.
