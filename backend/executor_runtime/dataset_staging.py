"""Safe, bounded dataset staging for executor handoff.

This module copies explicitly selected regular files into a private temporary
staging directory. It never executes files and does not grant a sandbox access
to the source dataset tree.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import tempfile
from pathlib import Path, PurePosixPath
from typing import Iterable


class StagingError(ValueError):
    """Input could not be staged safely."""


def _safe_relative_path(value: str) -> PurePosixPath:
    if not isinstance(value, str) or not value or "\\" in value or "\\x00" in value:
        raise StagingError("Paths must be non-empty relative POSIX paths.")
    raw_parts = value.split("/")
    path = PurePosixPath(value)
    if path.is_absolute() or any(part in ("", ".", "..") for part in raw_parts):
        raise StagingError(f"Unsafe relative path: {value!r}")
    if path.parts and ":" in path.parts[0]:
        raise StagingError("Drive-qualified paths are not allowed.")
    return path


def _source_file(root: Path, relative: PurePosixPath) -> Path:
    candidate = root.joinpath(*relative.parts)
    current = root
    for part in relative.parts:
        current = current / part
        try:
            mode = current.lstat().st_mode
        except OSError as exc:
            raise StagingError(f"Cannot inspect input path {relative}: {exc}") from exc
        if stat.S_ISLNK(mode):
            raise StagingError(f"Symlinks are not allowed: {relative}")
    try:
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(root)
    except (OSError, ValueError) as exc:
        raise StagingError(f"Input escapes source root or does not exist: {relative}") from exc
    if not resolved.is_file():
        raise StagingError(f"Only regular files may be staged: {relative}")
    return resolved


def _copy_hash(source: Path, destination: Path, max_file_bytes: int) -> tuple[int, str]:
    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(source, flags)
    except OSError as exc:
        raise StagingError(f"Unable to safely open source file: {source.name}") from exc
    digest = hashlib.sha256()
    size = 0
    try:
        with os.fdopen(fd, "rb", closefd=True) as src, destination.open("xb") as dst:
            os.chmod(destination, 0o600)
            while True:
                chunk = src.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > max_file_bytes:
                    raise StagingError(f"File exceeds configured size limit: {source.name}")
                digest.update(chunk)
                dst.write(chunk)
            dst.flush()
            os.fsync(dst.fileno())
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    return size, digest.hexdigest()


def stage_dataset(
    source_root: str | os.PathLike[str],
    relative_paths: Iterable[str],
    staging_parent: str | os.PathLike[str],
    *,
    max_files: int = 1000,
    max_total_bytes: int = 2 * 1024 * 1024 * 1024,
    max_file_bytes: int = 512 * 1024 * 1024,
) -> dict:
    """Stage explicit file paths; returns directory and a hash-bearing manifest.

    The source tree must be controlled by the SDIX host. The copy is a snapshot
    of bytes read during staging, not a filesystem-level atomic snapshot.
    """
    raw_paths = list(relative_paths)
    if not raw_paths:
        raise StagingError("At least one file must be selected.")
    if len(raw_paths) > max_files:
        raise StagingError("Selected file count exceeds configured limit.")
    if max_files <= 0 or max_total_bytes <= 0 or max_file_bytes <= 0:
        raise StagingError("Limits must be positive.")

    root_arg = Path(source_root)
    if root_arg.is_symlink():
        raise StagingError("Source root must not be a symlink.")
    root = root_arg.resolve(strict=True)
    if not root.is_dir():
        raise StagingError("Source root must be a directory.")

    parent_arg = Path(staging_parent)
    parent = parent_arg.resolve(strict=True)
    if not parent.is_dir():
        raise StagingError("Staging parent must be a directory.")

    relatives = [_safe_relative_path(item) for item in raw_paths]
    if len(set(relatives)) != len(relatives):
        raise StagingError("Duplicate input paths are not allowed.")

    staging_dir = Path(tempfile.mkdtemp(prefix="sdix-stage-", dir=parent))
    os.chmod(staging_dir, 0o700)
    records = []
    total = 0
    try:
        for relative in relatives:
            source = _source_file(root, relative)
            target = staging_dir.joinpath(*relative.parts)
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            current_dir = staging_dir
            for part in relative.parts[:-1]:
                current_dir = current_dir / part
                os.chmod(current_dir, 0o700)
            remaining_budget = max_total_bytes - total
            size, digest = _copy_hash(source, target, min(max_file_bytes, remaining_budget))
            total += size
            if total > max_total_bytes:
                raise StagingError("Dataset exceeds configured total size limit.")
            # Re-hash the staged bytes before recording a successful handoff.
            verify = hashlib.sha256(target.read_bytes()).hexdigest()
            if verify != digest:
                raise StagingError(f"Staged file checksum mismatch: {relative}")
            records.append({
                "path": relative.as_posix(),
                "size_bytes": size,
                "sha256": digest,
            })

        manifest = {
            "manifest_version": 1,
            "files": records,
            "file_count": len(records),
            "total_size_bytes": total,
        }
        manifest_bytes = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
        manifest["manifest_sha256"] = hashlib.sha256(manifest_bytes).hexdigest()
        manifest_path = staging_dir / "manifest.json"
        with manifest_path.open("xb") as f:
            f.write(json.dumps(manifest, sort_keys=True, indent=2).encode())
            f.flush()
            os.fsync(f.fileno())
        os.chmod(manifest_path, 0o600)
        return {
            "staging_dir": str(staging_dir),
            "manifest_path": str(manifest_path),
            "manifest": manifest,
        }
    except Exception:
        shutil.rmtree(staging_dir, ignore_errors=True)
        raise


def cleanup_staging(staging_dir: str | os.PathLike[str], staging_parent: str | os.PathLike[str]) -> None:
    """Delete only a staging directory directly beneath the configured parent."""
    parent = Path(staging_parent).resolve(strict=True)
    candidate = Path(staging_dir).resolve(strict=True)
    if candidate.parent != parent or not candidate.name.startswith("sdix-stage-"):
        raise StagingError("Refusing cleanup outside the managed staging directory.")
    if candidate.is_symlink():
        raise StagingError("Refusing to clean a symlink.")
    shutil.rmtree(candidate)
