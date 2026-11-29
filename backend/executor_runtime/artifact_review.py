"""Fail-closed integrity, format checks, malware-scan gate, and human decision.

This module never renders, executes, extracts, or serves quarantined artifacts.
Only bounded text formats are validated here. Other formats remain unsupported.
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import stat
from pathlib import Path, PurePosixPath
from typing import Callable

from artifact_quarantine import StagingError

MAX_TEXT_VALIDATION_BYTES = 2 * 1024 * 1024
MAX_CSV_ROWS = 100_000
MAX_CSV_COLUMNS = 10_000

Scanner = Callable[[Path], str]


def _canonical(value: dict) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _manifest_integrity(manifest: dict) -> bool:
    supplied = manifest.get("manifest_sha256")
    if not isinstance(supplied, str):
        return False
    payload = dict(manifest)
    payload.pop("manifest_sha256", None)
    return hashlib.sha256(_canonical(payload)).hexdigest() == supplied


def _safe_path(value: str) -> PurePosixPath:
    if not isinstance(value, str) or not value or "\\" in value:
        raise StagingError("Manifest contains an invalid path.")
    parts = value.split("/")
    path = PurePosixPath(value)
    if path.is_absolute() or any(p in ("", ".", "..") for p in parts):
        raise StagingError("Manifest path traversal or absolute path rejected.")
    return path


def _verify_files(quarantine: Path, manifest: dict) -> list[dict]:
    records = manifest.get("files")
    if not isinstance(records, list) or not records:
        raise StagingError("Manifest has no file records.")
    checked = []
    seen = set()
    for record in records:
        if not isinstance(record, dict):
            raise StagingError("Invalid manifest record.")
        relative = _safe_path(record.get("path"))
        if relative.as_posix() in seen:
            raise StagingError("Duplicate manifest path.")
        seen.add(relative.as_posix())
        target = quarantine.joinpath(*relative.parts)
        current = quarantine
        for part in relative.parts:
            current = current / part
            mode = current.lstat().st_mode
            if stat.S_ISLNK(mode):
                raise StagingError("Quarantine symlink detected.")
        if not stat.S_ISREG(target.lstat().st_mode):
            raise StagingError("Quarantined artifact is not a regular file.")
        digest = hashlib.sha256()
        size = 0
        with target.open("rb") as f:
            while chunk := f.read(1024 * 1024):
                size += len(chunk)
                digest.update(chunk)
        if size != record.get("size_bytes") or digest.hexdigest() != record.get("sha256"):
            raise StagingError(f"Artifact integrity mismatch: {relative}")
        checked.append({"path": relative.as_posix(), "size_bytes": size, "sha256": digest.hexdigest(), "extension": target.suffix.lower()})
    if len(checked) != manifest.get("file_count"):
        raise StagingError("Manifest file count mismatch.")
    return checked


def _validate_text_file(path: Path, ext: str) -> dict:
    size = path.stat().st_size
    if size > MAX_TEXT_VALIDATION_BYTES:
        return {"status": "unsupported", "reason": "Text validation size limit exceeded."}
    raw = path.read_bytes()
    if b"\x00" in raw:
        return {"status": "invalid", "reason": "NUL byte detected in text artifact."}
    try:
        text = raw.decode("utf-8-sig", errors="strict")
    except UnicodeDecodeError:
        return {"status": "invalid", "reason": "Text is not valid UTF-8."}
    if ext in (".txt", ".md"):
        return {"status": "valid", "format": ext[1:], "bytes_checked": size}
    if ext == ".json":
        try:
            parsed = json.loads(text)
        except (json.JSONDecodeError, RecursionError, ValueError):
            return {"status": "invalid", "reason": "JSON parsing failed."}
        return {"status": "valid", "format": "json", "top_level_type": type(parsed).__name__, "bytes_checked": size}
    if ext == ".csv":
        try:
            reader = csv.reader(text.splitlines())
            rows = 0
            width = None
            for row in reader:
                rows += 1
                if rows > MAX_CSV_ROWS:
                    return {"status": "unsupported", "reason": "CSV row limit exceeded."}
                if len(row) > MAX_CSV_COLUMNS:
                    return {"status": "unsupported", "reason": "CSV column limit exceeded."}
                if width is None:
                    width = len(row)
                elif len(row) != width:
                    return {"status": "invalid", "reason": f"CSV row {rows} has inconsistent column count."}
            if rows == 0 or width == 0:
                return {"status": "invalid", "reason": "CSV is empty."}
            return {"status": "valid", "format": "csv", "rows": rows, "columns": width, "bytes_checked": size}
        except (csv.Error, UnicodeError, ValueError):
            return {"status": "invalid", "reason": "CSV parsing failed."}
    return {"status": "unsupported", "reason": "No safe validator is enabled for this format."}


def inspect_quarantine(quarantine_dir: str | os.PathLike[str], manifest: dict, scanner: Scanner | None = None) -> dict:
    """Return a report. Approval eligibility requires integrity, supported format, and scanner clean."""
    root_arg = Path(quarantine_dir)
    if root_arg.is_symlink():
        raise StagingError("Quarantine root must not be a symlink.")
    root = root_arg.resolve(strict=True)
    if not root.is_dir():
        raise StagingError("Quarantine root must be a directory.")
    if not _manifest_integrity(manifest):
        return {"status": "blocked", "integrity": "manifest_invalid", "reason": "Manifest hash invalid.", "items": []}

    try:
        files = _verify_files(root, manifest)
    except (OSError, StagingError, TypeError, ValueError) as exc:
        return {"status": "blocked", "integrity": "file_integrity_failed", "reason": str(exc), "items": []}

    items = []
    all_valid = True
    all_scanned_clean = scanner is not None
    for file_record in files:
        path = root.joinpath(*_safe_path(file_record["path"]).parts)
        validation = _validate_text_file(path, file_record["extension"])
        if validation["status"] != "valid":
            all_valid = False
        scan = "unavailable"
        if scanner is not None:
            try:
                scan = scanner(path)
            except Exception:
                scan = "error"
            if scan != "clean":
                all_scanned_clean = False
        items.append({**file_record, "validation": validation, "scan": scan})

    if not all_valid:
        status = "blocked_validation"
    elif scanner is None:
        status = "blocked_scanner_missing"
    elif not all_scanned_clean:
        status = "blocked_scan"
    else:
        status = "eligible_for_human_review"
    return {
        "status": status,
        "integrity": "verified",
        "manifest_sha256": manifest["manifest_sha256"],
        "items": items,
        "approval_allowed": status == "eligible_for_human_review",
    }


def record_human_decision(report: dict, decision: str, reviewer_id: str, reason: str) -> dict:
    """Record explicit approve/reject; approval cannot bypass scan or format gates."""
    if decision not in {"approve", "reject"}:
        raise StagingError("Decision must be approve or reject.")
    if not isinstance(reviewer_id, str) or not reviewer_id.strip():
        raise StagingError("Reviewer identity is required.")
    if not isinstance(reason, str) or not reason.strip():
        raise StagingError("Decision reason is required.")
    if decision == "approve" and report.get("approval_allowed") is not True:
        raise StagingError("Approval denied: required integrity, validation, and malware-scan gates are not satisfied.")
    return {
        "status": "approved" if decision == "approve" else "rejected",
        "reviewer_id": reviewer_id.strip(),
        "reason": reason.strip(),
        "reviewed_manifest_sha256": report.get("manifest_sha256"),
    }
