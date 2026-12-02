# Secure Dataset Intake — Design v0.1

## Threat model
Treat every upload, filename, claimed MIME type, archive, parser result, and user-provided metadata as untrusted. The upload API must not execute uploaded content, render it inline, or make it publicly addressable.

## Initial accepted formats
Start with CSV, JSON, and UTF-8 plain text only. Archives, executable formats, office documents, images, audio, video, and unknown formats are rejected until dedicated inspectors and isolation controls exist.

## Intake limits
- Initial configurable per-file limit: 20 MiB (below the ClamAV stream limit default).
- Request body limit and upload handler limit must be aligned.
- Enforce byte count while reading, not only Content-Length.
- No archive extraction in the intake service.
- JSON parse/validation must remain within configured limits.
- Do not trust browser Content-Type or filename extension alone.
- Require text decoding to be valid UTF-8 (UTF-8 BOM may be tolerated).
- Reject null-byte content and format mismatches.

## Private storage
- Store content outside static/public web roots.
- Generate server-side random object names; never use user filenames as storage paths.
- Keep original filename only as sanitized display metadata.
- Files are not downloadable through an API until a separate authorization and release policy exists.
- Production must use private object storage with encryption, tenant-scoped credentials, and lifecycle controls; local filesystem storage is for development only.

### Legacy private-storage keys

Migration `0003_tenant_scoped_private_storage` changes the key used for new uploads but does not copy existing `pending/` objects. Existing database references continue to open through the configured private storage backend until the operator runs `migrate_legacy_artifact_storage`; the command derives the tenant-scoped destination only from database relationships, verifies byte size and SHA-256, and updates the reference after verification. It defaults to dry-run and never deletes the source. Retain legacy objects until all references are migrated, a protected backup is verified, and the applicable retention/cleanup approval is complete; cleanup is a separate operational action.

## Lifecycle
1. Authenticate caller and verify active organisation membership.
2. Reject auditor role for write actions.
3. Validate request/file limits and allowlisted extension.
4. Inspect content signatures/encoding and parse minimal format structure safely.
5. Stream bytes into private quarantine while computing SHA-256.
6. Create an immutable DatasetVersion and Artifact record in quarantine state.
7. Record audit event and intake result.
8. A separate scanner/inspection worker transitions artifact state; no file is considered clean merely because intake succeeded.

## State model
- quarantined: accepted into private storage, pending scanner/inspection.
- scanning: worker has claimed processing.
- clean: scanner completed without detected threats; this is not a legal/quality approval.
- rejected: policy or scanner rejected content.
- failed: processing failed; automatic worker retries are bounded to three attempts, with an explicit operator retry available after dead-letter review.

## Security controls
- Random storage keys; no path traversal.
- Content validation independent of client MIME.
- Stream hashing and byte limits.
- Private storage and no direct public URLs.
- Tenant checks on every artifact lookup.
- Parser/inspector isolation, CPU/memory/time limits, and network denial are required before deeper inspection.
- Scanner adapter must have a timeout and explicit unavailable/error state; fail closed for release.
- Audit events contain only allowlisted metadata, never raw file content.

## Explicit non-goals
The first intake iteration does not guarantee malware-free content, validate scientific truth, establish rights, or permit download/training/redistribution. It only safely accepts a limited set of formats into quarantine for controlled processing.


## Implementation status
The endpoint accepts CSV, JSON, and TXT into private quarantine and records an immutable dataset version plus Artifact metadata. The ClamAV adapter uses the INSTREAM protocol and fails closed on unavailable, empty, or error responses. Scan requests are persisted in a transactional outbox; Celery dispatch and lease recovery require the `inspections` operational worker, a dedicated `scanning` worker, and Beat. The outbox uses bounded broker, delivery, and worker retries with stale-task fencing; dead-letter events require operator review. Intake success means only that the file passed limited acceptance checks and was stored; scanner clearance is not human approval or content-quality approval. No artifact download endpoint exists. Local storage is development-only; production must provide shared private storage, PostgreSQL, Redis, ClamAV, and the documented worker/Beat processes.
