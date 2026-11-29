# Artifact quarantine intake

Outputs from the sandbox are untrusted. This module copies bounded regular files into
an isolated quarantine directory and marks the manifest `review_required`.

## Controls

- No archive extraction or recursive archive parsing
- Reject symlink directories, symlink files and special files
- Extension allowlist; executable/script and archive formats blocked
- Maximum file count, per-file size and aggregate bytes
- Quarantine directory mode 0700; files mode 0600
- SHA-256 during copy and checksum verification of copied output
- Manifest records relative path, extension, size, digest, source and review state
- Partial quarantine deleted on failure
- Cleanup constrained to managed quarantine directories

## Operator policy

Quarantine is not approval. Do not preview/open artifacts in a privileged application,
serve them inline, execute them, or publish them automatically. A later review process
must run malware/content scanning, format validation, provenance checks and human
approval before artifacts become visible to a research project. Treat extension and
manifest metadata as untrusted.

The source output directory must be an executor-owned handoff area and must not contain
host secrets or unrelated files. The host intake process must be isolated from the
sandbox and must not trust source paths or names.
