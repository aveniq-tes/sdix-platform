import hashlib
import hmac


MAX_VERIFIED_ARTIFACT_BYTES = 20 * 1024 * 1024


def verify_artifact_content(artifact, *, expected_version=None, max_bytes=MAX_VERIFIED_ARTIFACT_BYTES):
    """Verify a private artifact's storage identity, metadata, and current bytes."""
    storage_key = artifact.file.name
    if not storage_key:
        return False, "storage_identity_missing", None, None
    if expected_version is not None:
        if artifact.dataset_version_id != expected_version.pk:
            return False, "version_mismatch", None, None
        if expected_version.checksum_sha256 and not hmac.compare_digest(
            artifact.checksum_sha256.lower(), expected_version.checksum_sha256.lower()
        ):
            return False, "version_checksum_mismatch", None, None
        if expected_version.byte_size is not None and artifact.byte_size != expected_version.byte_size:
            return False, "version_size_mismatch", None, None
    try:
        if artifact.byte_size > max_bytes:
            return False, "size_limit_exceeded", None, None
        with artifact.file.open("rb") as source:
            content = source.read(max_bytes + 1)
    except Exception:
        return False, "storage_unavailable", None, None
    if len(content) > max_bytes:
        return False, "size_limit_exceeded", None, None
    if len(content) != artifact.byte_size:
        return False, "size_mismatch", None, len(content)
    digest = hashlib.sha256(content).hexdigest()
    if not hmac.compare_digest(digest, artifact.checksum_sha256.lower()):
        return False, "checksum_mismatch", digest, len(content)
    if expected_version is not None and expected_version.checksum_sha256 and not hmac.compare_digest(
        digest, expected_version.checksum_sha256.lower()
    ):
        return False, "version_checksum_mismatch", digest, len(content)
    return True, "verified", digest, len(content)