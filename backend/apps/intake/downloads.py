"""Open an approved private artifact without following mutable filesystem paths."""
import hashlib
import hmac
import os
import stat
from pathlib import Path

from django.conf import settings

from executor_runtime.quarantine_integrity import QuarantineIntegrityError


def open_verified_artifact(artifact):
    """Return a file object backed by the verified file descriptor.

    The file is opened through descriptor-relative O_NOFOLLOW traversal, then
    hashed through that same descriptor. The returned descriptor is rewound
    and remains bound to the verified inode while the response streams.
    """
    nofollow = getattr(os, "O_NOFOLLOW", None)
    directory_flag = getattr(os, "O_DIRECTORY", None)
    if nofollow is None or directory_flag is None:
        raise QuarantineIntegrityError(
            "Platform does not support safe no-follow artifact access."
        )

    storage = artifact.file.storage
    root = Path(storage.location)
    relative_name = artifact.file.name
    if not isinstance(relative_name, str) or not relative_name or "\\" in relative_name:
        raise QuarantineIntegrityError("Artifact storage key is invalid.")

    parts = relative_name.split("/")
    if (
        relative_name.startswith("/")
        or (len(relative_name) >= 2 and relative_name[1] == ":")
        or any(part in {"", ".", ".."} for part in parts)
    ):
        raise QuarantineIntegrityError("Artifact storage key is not a safe relative path.")

    allowed_suffixes = {".csv", ".json", ".txt"}
    suffix = Path(parts[-1]).suffix.lower()
    if suffix not in allowed_suffixes:
        raise QuarantineIntegrityError("Artifact extension is not permitted.")

    root_flags = os.O_RDONLY | directory_flag | nofollow
    try:
        root_fd = os.open(root, root_flags)
    except OSError as exc:
        raise QuarantineIntegrityError("Private artifact storage root is unavailable.") from exc

    file_fd = None
    try:
        if not stat.S_ISDIR(os.fstat(root_fd).st_mode):
            raise QuarantineIntegrityError("Private artifact root is not a directory.")

        current_fd = os.dup(root_fd)
        try:
            for component in parts[:-1]:
                try:
                    next_fd = os.open(
                        component,
                        os.O_RDONLY | directory_flag | nofollow,
                        dir_fd=current_fd,
                    )
                except OSError as exc:
                    raise QuarantineIntegrityError(
                        "Artifact path contains a missing or unsafe directory."
                    ) from exc
                os.close(current_fd)
                current_fd = next_fd

            try:
                file_fd = os.open(
                    parts[-1],
                    os.O_RDONLY | nofollow,
                    dir_fd=current_fd,
                )
            except OSError as exc:
                raise QuarantineIntegrityError(
                    "Artifact file is missing or unsafe."
                ) from exc
        finally:
            os.close(current_fd)
    finally:
        os.close(root_fd)

    try:
        info = os.fstat(file_fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise QuarantineIntegrityError(
                "Artifact must be a single-link regular file."
            )

        max_bytes = getattr(settings, "SDIX_MAX_UPLOAD_BYTES", 64 * 1024 * 1024)
        if info.st_size != artifact.byte_size or info.st_size < 1 or info.st_size > max_bytes:
            raise QuarantineIntegrityError("Artifact size no longer matches its approved record.")

        digest = hashlib.sha256()
        total = 0
        while True:
            chunk = os.read(file_fd, 1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise QuarantineIntegrityError("Artifact exceeds the permitted size.")
            digest.update(chunk)

        if total != artifact.byte_size or not hmac.compare_digest(
            digest.hexdigest(), artifact.checksum_sha256.lower()
        ):
            raise QuarantineIntegrityError(
                "Artifact bytes no longer match the approved checksum."
            )

        os.lseek(file_fd, 0, os.SEEK_SET)
        verified_file = os.fdopen(file_fd, "rb")
        file_fd = None
        return verified_file
    except Exception:
        if file_fd is not None:
            os.close(file_fd)
        raise
