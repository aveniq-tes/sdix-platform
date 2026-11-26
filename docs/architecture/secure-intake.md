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
- failed: processing failed; retry may be permitted.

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
The current endpoint accepts CSV, JSON, and TXT into private local quarantine and records an immutable dataset version plus Artifact metadata. The ClamAV adapter uses the INSTREAM protocol, fails closed on unavailable/empty/error responses, and supports a management worker that records clean/rejected/failed outcomes. Stale scanning records can be recovered. The default limit is 20 MiB. A ClamAV stream-protocol adapter and management worker are implemented; scanner availability, protocol result, and scan outcome remain fail-closed. A default 20 MiB cap stays below ClamAV's common 25 MB stream limit. A server-side 25 MiB default limit is configurable. Validation is intentionally shallow: JSON is parsed within the size cap; CSV checks a UTF-8 sample and first row; TXT is UTF-8 checked. Intake success means only that the file passed the limited acceptance checks and was stored; no malware scan or content quality approval has occurred. No artifact download endpoint exists. Local storage is ephemeral/development-only; production object storage and scanner worker remain outstanding.
