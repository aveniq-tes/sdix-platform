# Artifact Promotion Boundary

## Status

Design only. This document does not implement promotion, change artifact review state,
move files, expose downloads, or register datasets.

## Goal

Promotion is the controlled transition from an approved, quarantined artifact to a
registered research asset. Approval is necessary but not sufficient: the promotion
service must re-validate the stored bytes and authorize the destination.

## Required invariants

1. **Approval is bound to content.** The promotion request references the review UUID
   and its exact SHA-256 manifest digest. It must not trust a client-supplied digest
   without comparing it with the persisted review.
2. **Approved state is required.** Blocked, pending, rejected, or stale reviews cannot
   be promoted. The service re-reads the review under a database lock.
3. **Organization isolation.** The review, requesting actor, target project/dataset,
   and destination must belong to the same organization. Do not disclose whether an
   inaccessible review or destination exists.
4. **Re-verify bytes.** Before copying, verify the quarantine manifest and every file's
   path, type, size, and digest. Reject symlinks, special files, traversal, duplicate
   paths, changed files, and unexpected files.
5. **No direct move from quarantine.** Promotion copies verified bytes into a distinct
   managed storage area. The quarantine source remains intact until retention policy
   permits deletion. Copy must be atomic at the destination (temporary object followed
   by commit/rename where supported).
6. **No implicit public access.** Promoted assets are private by default. Promotion
   does not publish, create public URLs, generate previews, execute code, or grant
   access to a broader audience.
7. **Idempotency.** A stable promotion request key and review/digest/destination tuple
   must prevent duplicate registration. Replays return the same promotion result or
   a conflict if the tuple differs.
8. **Auditability.** Record actor, organization, review ID, digest, destination,
   promotion ID, storage result, timestamps, and failure reason. Audit events must
   not contain credentials, raw file contents, or private storage paths.
9. **Failure-safe ordering.** Storage work is outside the database transaction but
   coordinated through a durable state machine/outbox. Never mark the dataset
   registered before storage verification succeeds. Failed/partial copies are cleaned
   safely and reconciled.
10. **Concurrency.** Serialize promotion attempts for a review/destination with database
    locks or a unique constraint. Two concurrent requests must not create duplicate
    assets or bypass a review decision.
11. **Human governance.** A promotion is a technical transfer, not a new approval.
    If destination policy requires a separate curator approval, keep that as a distinct
    state and gate.
12. **Least privilege.** Separate permissions for reviewing, promoting, managing a
    destination, and publishing. An auditor can inspect history but cannot promote
    unless explicitly granted a promotion role.

## Proposed lifecycle

`approved review` → `promotion_requested` → `copying` → `storage_verified`
→ `registered_private`

Failure paths:
- `promotion_failed`: retryable, with a bounded retry policy and sanitized reason.
- `integrity_failed`: terminal until a new review is created; quarantine and destination
  remain inaccessible.
- `cancelled`: only before the irreversible registration step, with an audit event.

## Service/API contract (future implementation)

- Request: review ID, destination project/dataset ID, idempotency key, and optional
  human-readable rationale.
- Server derives organization and source manifest from persisted review data.
- Server checks active membership and a dedicated `artifact_promote` permission.
- Response contains promotion ID, state, dataset/asset ID if registered, and digest.
- No quarantine reference, raw path, signed URL, or storage credentials are returned.

## Storage contract

The storage adapter must expose narrowly scoped operations:
- read a quarantined object by opaque server-side reference;
- verify manifest and stream hashes;
- write to a private destination using a temporary object;
- verify destination hashes;
- commit the destination object atomically where possible;
- delete only service-created temporary objects within a configured managed root.

The adapter must reject path escapes, symlinks, non-regular files, and arbitrary
caller-provided storage locations. It must not accept a user-controlled filesystem path.

## Required tests before implementation is considered complete

- review states and stale/mismatched digest are rejected;
- membership, permission, and tenant checks (including cross-tenant review and target);
- manifest changed, file changed, extra/missing file, symlink, special file, traversal,
  and size-limit violations;
- retry and idempotency behavior;
- two simultaneous requests produce one promotion;
- failure during copy, verification, registration, or audit leaves no accessible partial
  asset and is recoverable;
- source quarantine is unchanged;
- registered assets are private and cannot be downloaded without dataset authorization;
- API response and logs never disclose source/destination paths or file content;
- full integration tests against the actual storage backend and migration checks.

## Explicitly out of scope

Preview/rendering, archive extraction, execution, public publishing, automatic deletion
of quarantine, and unrestricted file-serving endpoints.
