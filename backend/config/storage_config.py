"""Validation for SDIX private S3 storage configuration."""

import ipaddress
import re
from urllib.parse import urlsplit

from django.core.exceptions import ImproperlyConfigured


_BUCKET_PATTERN = re.compile(r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$")
_ADDRESSING_STYLES = {"auto", "path", "virtual"}
_ENCRYPTION_MODES = {"AES256", "aws:kms"}


def validate_s3_storage_config(
    *,
    bucket,
    region,
    endpoint_url,
    addressing_style,
    encryption,
    kms_key_id,
    debug,
):
    """Fail fast on invalid S3 settings without contacting the provider."""
    if not bucket:
        raise ImproperlyConfigured("SDIX_S3_BUCKET is required for S3 private storage.")
    if not _BUCKET_PATTERN.fullmatch(bucket):
        raise ImproperlyConfigured(
            "SDIX_S3_BUCKET must be a 3-63 character lowercase S3-compatible bucket name."
        )
    if ".." in bucket or ".-" in bucket or "-." in bucket:
        raise ImproperlyConfigured("SDIX_S3_BUCKET contains an invalid dot/hyphen sequence.")
    try:
        ipaddress.ip_address(bucket)
    except ValueError:
        pass
    else:
        raise ImproperlyConfigured("SDIX_S3_BUCKET cannot be formatted as an IP address.")

    if not region:
        raise ImproperlyConfigured("SDIX_S3_REGION is required for S3 private storage.")

    if addressing_style not in _ADDRESSING_STYLES:
        allowed = ", ".join(sorted(_ADDRESSING_STYLES))
        raise ImproperlyConfigured(
            f"SDIX_S3_ADDRESSING_STYLE must be one of: {allowed}."
        )

    if encryption not in _ENCRYPTION_MODES:
        raise ImproperlyConfigured("SDIX_S3_ENCRYPTION must be AES256 or aws:kms.")
    if encryption == "aws:kms" and not kms_key_id:
        raise ImproperlyConfigured(
            "SDIX_S3_KMS_KEY_ID is required when S3 KMS encryption is enabled."
        )
    if encryption == "AES256" and kms_key_id:
        raise ImproperlyConfigured(
            "SDIX_S3_KMS_KEY_ID must be empty when SDIX_S3_ENCRYPTION is AES256."
        )

    if endpoint_url:
        try:
            parsed = urlsplit(endpoint_url)
            hostname = parsed.hostname
            # Accessing .port also validates malformed port values.
            parsed.port
        except ValueError as exc:
            raise ImproperlyConfigured("SDIX_S3_ENDPOINT_URL is malformed.") from exc

        if parsed.scheme not in {"http", "https"} or not hostname:
            raise ImproperlyConfigured(
                "SDIX_S3_ENDPOINT_URL must be an absolute HTTP(S) URL."
            )
        if (
            parsed.username is not None
            or parsed.password is not None
            or "?" in endpoint_url
            or "#" in endpoint_url
        ):
            raise ImproperlyConfigured(
                "SDIX_S3_ENDPOINT_URL must not contain credentials, query parameters, or fragments."
            )
        if not debug and parsed.scheme != "https":
            raise ImproperlyConfigured(
                "SDIX_S3_ENDPOINT_URL must use HTTPS outside DEBUG mode."
            )
