"""Bounded artifact intake into quarantine; artifacts remain untrusted.

No archive extraction, execution, inline serving, or approval occurs here.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import tempfile
from pathlib import Path

from dataset_staging import StagingError


DEFAULT_ALLOWED_EXTENSIONS = {
    ".csv", ".json", ".txt", ".md", ".png", ".jpg", ".jpeg", ".pdf", ".parquet"
}
BLOCKED_EXTENSIONS = {
    ".exe", ".dll", ".so", ".dylib", ".bat", ".cmd", ".ps1", ".sh",
    ".py", ".pyc", ".pkl", ".pickle", ".jar", ".class", ".wasm",
    ".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar",
}


def _copy_file(source: Path, target: Path, max_bytes: int) -> tuple[int, str]:
    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(source, flags)
    except OSError as exc:
        raise StagingError(f"Cannot safely open artifact {source.name}") from exc
    size = 0
    digest = hashlib.sha256()
    try:
        with os.fdopen(fd, "rb") as src, target.open("xb") as dst:
            os.chmod(target, 0o600)
            while chunk := src.read(1024 * 1024):
                size += len(chunk)
                if size > max_bytes:
                    raise StagingError(f"Artifact exceeds size limit: {source.name}")
                digest.update(chunk)
                dst.write(chunk)
            dst.flush()
            os.fsync(dst.fileno())
    except Exception:
        target.unlink(missing_ok=True)
        raise
    return size, digest.hexdigest()


def quarantine_artifacts(
    output_root: str | os.PathLike[str],
    quarantine_parent: str | os.PathLike[str],
    *,
    max_files: int = 250,
    max_total_bytes: int = 256 * 1024 * 1024,
    max_file_bytes: int = 64 * 1024 * 1024,
    allowed_extensions: set[str] | None = None,
) -> dict:
    """Copy sandbox outputs into isolated quarantine and return review-required manifest."""
    root_arg = Path(output_root)
    if root_arg.is_symlink():
        raise StagingError("Artifact output root must not be a symlink.")
    root = root_arg.resolve(strict=True)
    if not root.is_dir():
        raise StagingError("Artifact output root must be a directory.")
    parent = Path(quarantine_parent).resolve(strict=True)
    if not parent.is_dir():
        raise StagingError("Quarantine parent must be a directory.")
    if max_files <= 0 or max_total_bytes <= 0 or max_file_bytes <= 0:
        raise StagingError("Limits must be positive.")
    allow = {ext.lower() if ext.startswith(".") else "." + ext.lower()
             for ext in (allowed_extensions or DEFAULT_ALLOWED_EXTENSIONS)}

    # Enumerate recursively without following symlinks; inspection failures fail closed.
    def walk_error(exc: OSError) -> None:
        raise StagingError(f"Cannot inspect artifact output tree: {exc}") from exc

    found: list[Path] = []
    for directory, dirnames, filenames in os.walk(root, followlinks=False, onerror=walk_error):
        base = Path(directory)
        for name in list(dirnames):
            path = base / name
            if path.is_symlink():
                raise StagingError("Symlink directories are forbidden in artifact outputs.")
        for name in filenames:
            path = base / name
            mode = path.lstat().st_mode
            if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
                raise StagingError(f"Only regular artifacts are accepted: {path.name}")
            found.append(path)
            if len(found) > max_files:
                raise StagingError("Artifact count exceeds configured limit.")
    if not found:
        raise StagingError("No output artifacts were produced.")

    quarantine_dir = Path(tempfile.mkdtemp(prefix="sdix-quarantine-", dir=parent))
    os.chmod(quarantine_dir, 0o700)
    records = []
    total = 0
    try:
        for source in sorted(found, key=lambda p: p.relative_to(root).as_posix()):
            relative = source.relative_to(root)
            ext = source.suffix.lower()
            if ext in BLOCKED_EXTENSIONS or ext not in allow:
                raise StagingError(f"Artifact type is not accepted for quarantine: {relative}")
            target = quarantine_dir / relative
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            target_dir = quarantine_dir
            for part in relative.parts[:-1]:
                target_dir = target_dir / part
                os.chmod(target_dir, 0o700)
            remaining = max_total_bytes - total
            size, digest = _copy_file(source, target, min(max_file_bytes, remaining))
            total += size
            if total > max_total_bytes:
                raise StagingError("Artifacts exceed total size limit.")
            verify = hashlib.sha256(target.read_bytes()).hexdigest()
            if verify != digest:
                raise StagingError(f"Artifact checksum mismatch: {relative}")
            records.append({
                "path": relative.as_posix(),
                "extension": ext,
                "size_bytes": size,
                "sha256": digest,
            })

        manifest = {
            "manifest_version": 1,
            "status": "review_required",
            "files": records,
            "file_count": len(records),
            "total_size_bytes": total,
            "source": "sandbox_output",
        }
        payload = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
        manifest["manifest_sha256"] = hashlib.sha256(payload).hexdigest()
        manifest_path = quarantine_dir / "manifest.json"
        with manifest_path.open("xb") as f:
            f.write(json.dumps(manifest, sort_keys=True, indent=2).encode())
            f.flush()
            os.fsync(f.fileno())
        os.chmod(manifest_path, 0o600)
        return {
            "quarantine_dir": str(quarantine_dir),
            "manifest_path": str(manifest_path),
            "manifest": manifest,
        }
    except Exception:
        shutil.rmtree(quarantine_dir, ignore_errors=True)
        raise


def cleanup_quarantine(quarantine_dir: str | os.PathLike[str],
                       quarantine_parent: str | os.PathLike[str]) -> None:
    parent = Path(quarantine_parent).resolve(strict=True)
    requested = Path(quarantine_dir)
    if requested.is_symlink():
        raise StagingError("Refusing to clean a symlink.")
    candidate = requested.resolve(strict=True)
    if candidate.parent != parent or not candidate.name.startswith("sdix-quarantine-"):
        raise StagingError("Refusing cleanup outside managed quarantine.")
    shutil.rmtree(candidate)
