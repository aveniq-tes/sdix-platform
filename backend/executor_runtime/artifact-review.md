# Artifact review lifecycle

Sandbox output is quarantined and remains private throughout inspection and review.

## Persisted identity

Each `ArtifactReviewFile` is bound to exactly one persisted `intake.Artifact`. The service
requires complete manifest-path-to-artifact bindings before a review can enter the pending
queue. It verifies the artifact's dataset organization, recorded SHA-256 digest, byte size,
scanner state, and private stored bytes. The binding is durable and protected from deletion.

The organization is resolved through
`Artifact.dataset_version.dataset.organization`; a review's organization is never trusted
as a substitute for checking the underlying dataset owner.

## Separate scanner clearance and human approval

- `quarantined`: uploaded to private storage; no clearance.
- `scanning`: scanner is processing the artifact.
- `clean`: scanner has cleared the artifact; it is eligible for human review.
- `approved`: an authorized human reviewer approved the exact review manifest.
- `rejected`: scanner or authorized reviewer rejected the artifact.
- `failed`: scanning failed; retry/recovery is governed separately.

A passing inspection report alone cannot create a pending review. Every file must map to a
real `clean` artifact with scanner name and version. The artifact's stored bytes are
re-hashed immediately before approval. Any mismatch, missing binding, organization
mismatch, or scanner-state mismatch blocks approval.

Approval updates the review and all linked artifacts in one database transaction, moving
`clean` artifacts to `approved`. Rejection moves linked artifacts to `rejected`.
Review events and organization audit events record the reviewer, decision, manifest digest,
and affected artifact IDs.

## Privacy boundary

The `approved` state is a governance decision, not a publication or access grant.
Quarantine storage remains private, has no public URL, and is created with restrictive
directory/file permissions. No file-serving, preview, extraction, execution, or automatic
dataset publication is introduced by this workflow.
