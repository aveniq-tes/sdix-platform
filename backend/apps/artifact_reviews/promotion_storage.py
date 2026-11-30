"""Verified, private copy of approved artifact bytes into isolated staging.

This module does not register, publish, or make copied bytes user-accessible.
The staging root must be private and separate from static/public storage.
"""
import hashlib
import hmac
import os
import stat
import uuid
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured, ValidationError

from apps.intake.downloads import open_verified_artifact
from executor_runtime.quarantine_integrity import QuarantineIntegrityError


_ALLOWED_EXTENSIONS = {".csv", ".json", ".txt"}
_CHUNK_SIZE = 1024 * 1024


def _safe_relative_path(value):
    if not isinstance(value, str) or not value or "\\" in value:
        raise ValidationError("Invalid promotion relative path.")
    parts = value.split("/")
    if value.startswith("/") or (len(value) > 1 and value[1] == ":"):
        raise ValidationError("Promotion path must be relative.")
    if any(part in {"", ".", ".."} for part in parts):
        raise ValidationError("Promotion path contains unsafe components.")
    if any(
        any(ord(character) < 32 or character == ":" for character in part)
        or part.endswith((" ", "."))
        for part in parts
    ):
        raise ValidationError("Promotion path contains non-portable characters.")
    if Path(parts[-1]).suffix.lower() not in _ALLOWED_EXTENSIONS:
        raise ValidationError("Promotion file extension is not allowed.")
    if any(len(part) > 255 for part in parts):
        raise ValidationError("Promotion path component is too long.")
    return parts


def _open_private_root():
    configured = Path(settings.SDIX_PRIVATE_PROMOTION_ROOT).expanduser()
    root_path = Path(os.path.abspath(configured))
    unsafe_shared_roots = {
        Path("/tmp"), Path("/var/tmp"), Path("/var"), Path("/home"),
        Path("/opt"), Path("/usr"), Path("/etc"), Path("/run"),
        Path("/dev"), Path("/proc"), Path("/sys"),
    }
    if root_path == Path("/") or root_path in unsafe_shared_roots:
        raise ImproperlyConfigured("Promotion staging root must be a dedicated private directory.")
    if root_path.is_symlink():
        raise ImproperlyConfigured("Promotion staging root cannot be a symlink.")

    static_root = Path(settings.STATIC_ROOT).resolve()
    upload_root = Path(settings.SDIX_PRIVATE_UPLOAD_ROOT).resolve()
    media_setting = str(settings.MEDIA_ROOT).strip()
    protected_roots = [static_root, upload_root]
    if media_setting:
        protected_roots.append(Path(media_setting).resolve())
    resolved_root = root_path.resolve()
    if any(
        resolved_root == protected or protected in resolved_root.parents
        or resolved_root in protected.parents
        for protected in protected_roots
    ):
        raise ImproperlyConfigured(
            "Promotion staging must be separate from quarantine, media, and static storage."
        )

    # Walk from the filesystem root using directory descriptors and O_NOFOLLOW.
    # Existing parent permissions are not modified; only the final private root
    # is forced to 0700.
    directory_flag = getattr(os, "O_DIRECTORY", None)
    nofollow = getattr(os, "O_NOFOLLOW", None)
    if directory_flag is None or nofollow is None:
        raise ImproperlyConfigured(
            "Promotion storage requires directory-descriptor and no-follow support."
        )
    current_fd = os.open("/", os.O_RDONLY | directory_flag | nofollow)
    try:
        for component in root_path.parts[1:]:
            try:
                os.mkdir(component, mode=0o700, dir_fd=current_fd)
            except FileExistsError:
                pass
            next_fd = os.open(
                component, os.O_RDONLY | directory_flag | nofollow, dir_fd=current_fd
            )
            os.close(current_fd)
            current_fd = next_fd
        if not stat.S_ISDIR(os.fstat(current_fd).st_mode):
            raise ImproperlyConfigured("Promotion staging root must be a directory.")
        os.fchmod(current_fd, 0o700)
        return current_fd, root_path
    except Exception:
        os.close(current_fd)
        raise


def _open_or_create_directory(parent_fd, name):
    directory_flag = getattr(os, "O_DIRECTORY", None)
    nofollow = getattr(os, "O_NOFOLLOW", None)
    if directory_flag is None or nofollow is None:
        raise ImproperlyConfigured(
            "Promotion storage requires directory-descriptor and no-follow support."
        )
    try:
        os.mkdir(name, mode=0o700, dir_fd=parent_fd)
    except FileExistsError:
        pass
    fd = os.open(
        name,
        os.O_RDONLY | directory_flag | nofollow,
        dir_fd=parent_fd,
    )
    if not stat.S_ISDIR(os.fstat(fd).st_mode):
        os.close(fd)
        raise QuarantineIntegrityError("Promotion destination component is not a directory.")
    os.fchmod(fd, 0o700)
    return fd


def _open_destination_directory(root_fd, promotion_id, attempt_id, relative_parts):
    current_fd = os.dup(root_fd)
    try:
        for component in [str(promotion_id), str(attempt_id), *relative_parts[:-1]]:
            next_fd = _open_or_create_directory(current_fd, component)
            os.close(current_fd)
            current_fd = next_fd
        return current_fd
    except Exception:
        os.close(current_fd)
        raise


def copy_approved_review_to_private_staging(*, promotion, review_files, attempt_id):
    """Copy each verified source to an isolated attempt directory, fail closed.

    A caller must persist the returned inventory and only then advance the
    promotion state. This function deliberately performs no destination
    registration and returns no absolute filesystem path.
    """
    if promotion.status not in {"requested", "copying"}:
        raise ValidationError("Promotion is not in a copyable state.")
    if promotion.review.status != "approved":
        raise ValidationError("Only approved reviews may be copied.")
    if promotion.review.inspection_report.get("approval_allowed") is not True:
        raise ValidationError("Review gate does not permit private promotion.")
    if promotion.manifest_sha256 != promotion.review.manifest_sha256:
        raise ValidationError("Promotion manifest digest is no longer bound to its review.")
    attempt_id = uuid.UUID(str(attempt_id))
    files = list(review_files)
    snapshot = promotion.review.manifest_snapshot
    if not isinstance(snapshot, dict):
        raise ValidationError("Approved review manifest snapshot is invalid.")
    snapshot_digest = snapshot.get("manifest_sha256")
    unsigned_snapshot = {key: value for key, value in snapshot.items() if key != "manifest_sha256"}
    canonical_snapshot = json.dumps(
        unsigned_snapshot, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    if not isinstance(snapshot_digest, str) or not hmac.compare_digest(
        hashlib.sha256(canonical_snapshot).hexdigest(), snapshot_digest.lower()
    ):
        raise QuarantineIntegrityError("Persisted review manifest digest is invalid.")
    if snapshot_digest.lower() != promotion.manifest_sha256.lower():
        raise QuarantineIntegrityError("Promotion digest does not match manifest snapshot.")
    expected_files = snapshot.get("files")
    if not isinstance(expected_files, list) or not expected_files or len(expected_files) != len(files):
        raise ValidationError("Promotion must copy every file in the approved manifest.")
    expected_by_path = {}
    for item in expected_files:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            raise ValidationError("Approved manifest file record is invalid.")
        if item["path"] in expected_by_path:
            raise ValidationError("Approved manifest contains duplicate paths.")
        expected_by_path[item["path"]] = item
    expected_total = 0
    for item in expected_files:
        size = item.get("size_bytes")
        if not isinstance(size, int) or isinstance(size, bool) or size < 1:
            raise ValidationError("Approved manifest file size is invalid.")
        expected_total += size
    if snapshot.get("file_count") != len(expected_files) or snapshot.get("total_size_bytes") != expected_total:
        raise QuarantineIntegrityError("Approved manifest totals are inconsistent.")
    for record in files:
        if record.review_id != promotion.review_id:
            raise ValidationError("Promotion file is not bound to the selected review.")
        expected = expected_by_path.get(record.relative_path)
        if (
            expected is None
            or expected.get("size_bytes") != record.size_bytes
            or str(expected.get("sha256", "")).lower() != str(record.sha256).lower()
            or expected.get("extension") != record.extension
        ):
            raise QuarantineIntegrityError("Promotion file binding differs from manifest.")
    if set(expected_by_path) != {record.relative_path for record in files}:
        raise ValidationError("Promotion file bindings do not cover the approved manifest.")
    if not files:
        raise ValidationError("Promotion has no approved files.")

    total_cap = int(getattr(settings, "SDIX_PROMOTION_MAX_TOTAL_BYTES", 1024 * 1024 * 1024))
    per_file_cap = int(settings.SDIX_MAX_UPLOAD_BYTES)
    if expected_total > total_cap:
        raise ValidationError("Promotion exceeds the configured total-size limit.")
    total_size = 0
    inventory = []
    root_fd, _root = _open_private_root()
    try:
        for record in sorted(files, key=lambda item: item.relative_path):
            parts = _safe_relative_path(record.relative_path)
            artifact = record.artifact
            if artifact is None or artifact.state != "approved":
                raise ValidationError("Promotion source is not approved.")
            source_org_id = artifact.dataset_version.dataset.organization_id
            if source_org_id != promotion.organization_id:
                raise ValidationError("Promotion source belongs to another organization.")
            expected_size = int(record.size_bytes)
            expected_digest = str(record.sha256).lower()
            if (
                expected_size < 1 or expected_size > per_file_cap
                or expected_digest != artifact.checksum_sha256.lower()
                or expected_size != artifact.byte_size
                or len(expected_digest) != 64
            ):
                raise QuarantineIntegrityError("Approved source metadata is inconsistent.")
            total_size += expected_size
            if total_size > total_cap:
                raise ValidationError("Promotion exceeds the configured total-size limit.")

            parent_fd = _open_destination_directory(root_fd, promotion.pk, attempt_id, parts)
            temp_name = f".promotion-{uuid.uuid4().hex}.partial"
            final_name = parts[-1]
            temp_fd = None
            source = None
            try:
                source = open_verified_artifact(artifact)
                temp_fd = os.open(
                    temp_name,
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
                    0o600,
                    dir_fd=parent_fd,
                )
                digest = hashlib.sha256()
                copied = 0
                while True:
                    chunk = source.read(_CHUNK_SIZE)
                    if not chunk:
                        break
                    copied += len(chunk)
                    if copied > expected_size or copied > per_file_cap:
                        raise QuarantineIntegrityError("Source exceeded its approved size.")
                    digest.update(chunk)
                    view = memoryview(chunk)
                    while view:
                        written = os.write(temp_fd, view)
                        if written <= 0:
                            raise OSError("short_write")
                        view = view[written:]
                os.fsync(temp_fd)
                if copied != expected_size or not hmac.compare_digest(digest.hexdigest(), expected_digest):
                    raise QuarantineIntegrityError("Copied bytes do not match approved checksum.")
                os.fchmod(temp_fd, 0o600)
                os.close(temp_fd)
                temp_fd = None
                # Hard-link publication is atomic and refuses to overwrite a
                # prior file, protecting idempotent retries from clobbering.
                os.link(
                    temp_name, final_name,
                    src_dir_fd=parent_fd, dst_dir_fd=parent_fd,
                    follow_symlinks=False,
                )
                os.unlink(temp_name, dir_fd=parent_fd)
                os.fsync(parent_fd)
                inventory.append({
                    "relative_path": record.relative_path,
                    "byte_size": copied,
                    "sha256": digest.hexdigest(),
                })
            finally:
                if source is not None:
                    source.close()
                if temp_fd is not None:
                    os.close(temp_fd)
                    try:
                        os.unlink(temp_name, dir_fd=parent_fd)
                    except FileNotFoundError:
                        pass
                os.close(parent_fd)
    finally:
        os.close(root_fd)

    return {
        "promotion_id": str(promotion.pk),
        "attempt_id": str(attempt_id),
        "file_count": len(inventory),
        "total_size_bytes": total_size,
        "files": inventory,
    }
