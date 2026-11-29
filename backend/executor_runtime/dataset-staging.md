# Secure dataset staging foundation

This module is a control-plane helper for staging an explicit set of files into a
private temporary directory. It does not execute code, start containers, or dispatch
research execution attempts.

## Contract

- Explicit relative file paths only; no globbing.
- Reject absolute paths, traversal, Windows drive paths, symlinks and non-regular files.
- Enforce configurable file count, per-file size and aggregate size ceilings.
- Copy into a unique private directory (mode 0700); staged files are mode 0600.
- Compute SHA-256 while copying and verify staged copy before producing the manifest.
- Record path, size and SHA-256 for each staged file.
- Manifest is written last and includes a manifest hash.
- Any error removes the partial staging directory.
- Cleanup refuses directories outside the configured staging parent or without the
  expected `sdix-stage-` name prefix.

## Example (local trusted host only)

    from dataset_staging import stage_dataset, cleanup_staging

    staged = stage_dataset(
        "/srv/sdix/datasets/version-42",
        ["measurements.csv", "protocol/readme.txt"],
        "/srv/sdix/executor-staging",
        max_files=500,
        max_total_bytes=1_000_000_000,
    )

    # Pass only staged_dir + manifest into a future isolated executor.
    # Do not mount the source dataset directory.
    cleanup_staging(staged["staging_dir"], "/srv/sdix/executor-staging")

## Security caveats

The source root and staging parent must be host-controlled directories. The function
checks paths and opens files without following the final symlink, but a hostile actor
with write access to the source tree could still race path changes. Use an immutable
dataset version, read-only source storage, or a separately controlled intake copy
before staging. The copy is not an atomic filesystem snapshot. Do not stage secrets,
credentials, or unrelated files. Future sandbox mounting must be read-only and limited
to this staged directory.
