"""Conservative reconciliation of unreferenced private intake objects."""

import logging
from datetime import timedelta
from pathlib import Path, PurePosixPath

from django.core.files.storage import FileSystemStorage
from django.utils import timezone

from .models import Artifact
from .storage import quarantine_storage

logger = logging.getLogger(__name__)

DEFAULT_ORPHAN_GRACE_PERIOD = timedelta(hours=48)
MINIMUM_ORPHAN_GRACE_PERIOD = timedelta(hours=24)
MAX_RECONCILIATION_BATCH = 1000
MAX_REPORTED_KEYS = 50


def _validate_local_storage_path(storage, key):
    """Reject local symlinks and paths that escape the configured storage root."""
    if not isinstance(storage, FileSystemStorage):
        return

    root = Path(storage.location).resolve()
    candidate = Path(storage.path(key))
    if candidate.is_symlink():
        raise RuntimeError("A private storage object or directory is a symbolic link.")

    resolved = candidate.resolve()
    if resolved != root and root not in resolved.parents:
        raise RuntimeError("A private storage key resolved outside its storage root.")

    current = root
    try:
        relative = candidate.absolute().relative_to(root)
    except ValueError as exc:
        raise RuntimeError("A private storage key escaped its storage root.") from exc

    for component in relative.parts:
        current = current / component
        if current.is_symlink():
            raise RuntimeError("A private storage path contains a symbolic link.")


def _walk_private_objects(storage):
    """Yield object keys below the application-owned organizations/ prefix."""
    pending = ["organizations"]
    while pending:
        directory = pending.pop()
        _validate_local_storage_path(storage, directory)
        directories, files = storage.listdir(directory)

        for child_directory in directories:
            relative = PurePosixPath(directory, child_directory).as_posix()
            if not relative.startswith("organizations/"):
                raise RuntimeError("Storage returned a directory outside the private namespace.")
            pending.append(relative)

        for filename in files:
            key = PurePosixPath(directory, filename).as_posix()
            if not key.startswith("organizations/"):
                raise RuntimeError("Storage returned an object outside the private namespace.")
            _validate_local_storage_path(storage, key)
            yield key


def reconcile_orphaned_artifacts(
    *,
    older_than=DEFAULT_ORPHAN_GRACE_PERIOD,
    limit=100,
    dry_run=True,
    now=None,
):
    """Find old private objects with no Artifact row; delete only after rechecking.

    Enumeration completes before deletion begins. If listing fails, no object is
    deleted. A 24-hour minimum grace period protects slow uploads and retries.
    """
    if older_than < MINIMUM_ORPHAN_GRACE_PERIOD:
        raise ValueError("The orphan cleanup grace period cannot be shorter than 24 hours.")

    limit = max(1, min(int(limit), MAX_RECONCILIATION_BATCH))
    now = now or timezone.now()
    cutoff = now - older_than
    result = {
        "scanned": 0,
        "eligible": 0,
        "deleted": 0,
        "would_delete": 0,
        "referenced": 0,
        "recent": 0,
        "errors": 0,
        "dry_run": bool(dry_run),
        "sample_keys": [],
    }

    candidates = []
    try:
        for key in _walk_private_objects(quarantine_storage):
            result["scanned"] += 1
            try:
                modified = quarantine_storage.get_modified_time(key)
                if timezone.is_naive(modified):
                    modified = timezone.make_aware(modified, timezone.get_current_timezone())
            except Exception:
                result["errors"] += 1
                logger.exception("Could not read modification time for private object %s", key)
                continue

            if modified > cutoff:
                result["recent"] += 1
                continue

            if Artifact.objects.filter(file=key).exists():
                result["referenced"] += 1
                continue

            result["eligible"] += 1
            if len(result["sample_keys"]) < MAX_REPORTED_KEYS:
                result["sample_keys"].append(key)
            if len(candidates) < limit:
                candidates.append(key)
    except Exception:
        result["errors"] += 1
        logger.exception("Private intake storage enumeration failed; no objects were deleted.")
        result["deleted"] = 0
        result["would_delete"] = 0
        return result

    if dry_run:
        result["would_delete"] = len(candidates)
        return result

    for key in candidates:
        try:
            _validate_local_storage_path(quarantine_storage, key)
            # Recheck immediately before deletion. The grace period prevents an
            # in-flight upload from being mistaken for an abandoned object.
            if Artifact.objects.filter(file=key).exists():
                result["referenced"] += 1
                continue
            if not quarantine_storage.exists(key):
                continue
            quarantine_storage.delete(key)
            result["deleted"] += 1
        except Exception:
            result["errors"] += 1
            logger.exception("Could not safely reconcile private object %s", key)

    return result
