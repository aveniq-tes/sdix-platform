"""Re-verify quarantined bytes using descriptor-relative, no-follow file access.

This is a host-side integrity primitive. It does not scan, preview, serve,
extract, execute, or approve artifacts.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import stat
from pathlib import Path


class QuarantineIntegrityError(ValueError):
    """Quarantine contents cannot be proven to match the supplied manifest."""


MAX_FILES = 250
MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_TOTAL_BYTES = 256 * 1024 * 1024


def _manifest_digest(manifest: dict) -> str:
    if not isinstance(manifest, dict):
        raise QuarantineIntegrityError("Manifest must be an object.")
    supplied = manifest.get("manifest_sha256")
    if not isinstance(supplied, str) or len(supplied) != 64:
        raise QuarantineIntegrityError("Manifest SHA-256 is required.")
    unsigned = {key: value for key, value in manifest.items() if key != "manifest_sha256"}
    try:
        payload = json.dumps(unsigned, sort_keys=True, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise QuarantineIntegrityError("Manifest contains invalid JSON values.") from exc
    calculated = hashlib.sha256(payload).hexdigest()
    if not hmac.compare_digest(supplied.lower(), calculated):
        raise QuarantineIntegrityError("Manifest digest does not match its contents.")
    return calculated


def _safe_parts(value: object) -> tuple[str, ...]:
    if not isinstance(value, str) or not value or "\\" in value:
        raise QuarantineIntegrityError("Manifest contains an unsafe relative path.")
    parts = value.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise QuarantineIntegrityError("Manifest contains an unsafe relative path.")
    if value.startswith("/") or (len(value) >= 2 and value[1] == ":"):
        raise QuarantineIntegrityError("Absolute paths are forbidden.")
    return tuple(parts)


def _open_directory(parent_fd: int, name: str) -> int:
    flags = os.O_RDONLY
    flags |= getattr(os, "O_DIRECTORY", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0)
    try:
        return os.open(name, flags, dir_fd=parent_fd)
    except OSError as exc:
        raise QuarantineIntegrityError("Quarantine path contains an unsafe or missing directory.") from exc


def _hash_open_file(fd: int, expected_size: int) -> tuple[int, str]:
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise QuarantineIntegrityError("Quarantined object must be a single-link regular file.")
    if info.st_size != expected_size:
        raise QuarantineIntegrityError("Quarantined file size does not match manifest.")
    digest = hashlib.sha256()
    size = 0
    while True:
        chunk = os.read(fd, 1024 * 1024)
        if not chunk:
            break
        size += len(chunk)
        if size > MAX_FILE_BYTES:
            raise QuarantineIntegrityError("Quarantined file exceeds size limit.")
        digest.update(chunk)
    if size != expected_size:
        raise QuarantineIntegrityError("Quarantined file changed while being verified.")
    return size, digest.hexdigest()


def verify_quarantine_directory(quarantine_dir: str | os.PathLike[str], manifest: dict) -> dict:
    """Verify every manifest file under a trusted quarantine directory.

    Uses openat-style descriptor traversal with O_NOFOLLOW for every path
    component, preventing symlink traversal and reducing path-swap races.
    The caller must supply a directory selected by trusted server-side state,
    never a path directly supplied by an API client.
    """
    digest = _manifest_digest(manifest)
    records = manifest.get("files")
    if not isinstance(records, list) or not records or len(records) > MAX_FILES:
        raise QuarantineIntegrityError("Manifest file count is outside permitted bounds.")

    root_arg = Path(quarantine_dir)
    if root_arg.is_symlink():
        raise QuarantineIntegrityError("Quarantine root must not be a symlink.")
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        root_fd = os.open(root_arg, flags)
    except OSError as exc:
        raise QuarantineIntegrityError("Cannot safely open quarantine root.") from exc

    seen: set[str] = set()
    total = 0
    verified = []
    try:
        root_info = os.fstat(root_fd)
        if not stat.S_ISDIR(root_info.st_mode):
            raise QuarantineIntegrityError("Quarantine root must be a directory.")
        for record in records:
            if not isinstance(record, dict):
                raise QuarantineIntegrityError("Manifest file record must be an object.")
            parts = _safe_parts(record.get("path"))
            relative = "/".join(parts)
            if relative in seen:
                raise QuarantineIntegrityError("Manifest contains duplicate paths.")
            seen.add(relative)

            expected_size = record.get("size_bytes")
            expected_hash = record.get("sha256")
            extension = record.get("extension")
            if (not isinstance(expected_size, int) or isinstance(expected_size, bool)
                    or expected_size < 1 or expected_size > MAX_FILE_BYTES):
                raise QuarantineIntegrityError("Manifest contains an invalid file size.")
            if (not isinstance(expected_hash, str) or len(expected_hash) != 64
                    or any(char not in "0123456789abcdef" for char in expected_hash.lower())):
                raise QuarantineIntegrityError("Manifest contains an invalid file digest.")
            suffix = Path(parts[-1]).suffix.lower()
            if not isinstance(extension, str) or extension != suffix:
                raise QuarantineIntegrityError("Manifest extension does not match file path.")

            current_fd = os.dup(root_fd)
            try:
                for component in parts[:-1]:
                    next_fd = _open_directory(current_fd, component)
                    os.close(current_fd)
                    current_fd = next_fd
                file_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
                try:
                    file_fd = os.open(parts[-1], file_flags, dir_fd=current_fd)
                except OSError as exc:
                    raise QuarantineIntegrityError("Quarantined file is missing or unsafe.") from exc
                try:
                    size, actual_hash = _hash_open_file(file_fd, expected_size)
                finally:
                    os.close(file_fd)
            finally:
                os.close(current_fd)

            if not hmac.compare_digest(actual_hash, expected_hash.lower()):
                raise QuarantineIntegrityError("Quarantined file digest does not match manifest.")
            total += size
            if total > MAX_TOTAL_BYTES:
                raise QuarantineIntegrityError("Quarantine exceeds aggregate size limit.")
            verified.append({
                "path": relative,
                "size_bytes": size,
                "sha256": actual_hash,
                "extension": suffix,
            })
    finally:
        os.close(root_fd)

    if manifest.get("file_count", len(records)) != len(records):
        raise QuarantineIntegrityError("Manifest file count does not match records.")
    if manifest.get("total_size_bytes", total) != total:
        raise QuarantineIntegrityError("Manifest aggregate size does not match records.")

    return {
        "status": "verified",
        "manifest_sha256": digest,
        "file_count": len(verified),
        "total_size_bytes": total,
        "files": verified,
    }
