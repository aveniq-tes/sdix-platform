"""Validation helpers for independently configurable administrative paths.

The admin path is an additional layer of obscurity, not authentication. Django
Admin continues to enforce staff status, permissions, CSRF and session checks.
"""

import hashlib
import re

from django.core.exceptions import ImproperlyConfigured

MAX_ADMIN_PATH_LENGTH = 128
MIN_ADMIN_PATH_LENGTH = 16

# First path segments that already exist or are conventionally reserved. A
# conflicting admin prefix would shadow or be shadowed by an existing route.
RESERVED_ADMIN_PATH_SEGMENTS = frozenset(
    {
        "admin",
        "api",
        "health",
        "mini-admin",
        "static",
        "media",
        "accounts",
        "oauth",
        "login",
        "logout",
        "favicon.ico",
        "robots.txt",
        "sitemap.xml",
    }
)

# Single URL path segment only: no slash, query, fragment, percent-encoding or
# whitespace. This deliberately excludes characters that need escaping.
_ADMIN_PATH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._~-]{15,127}$")


def derive_development_admin_path(secret_key, *, development_prefix="dev-admin"):
    """Return a stable dev-only admin path derived from SECRET_KEY.

    This avoids a new random path on every restart while keeping the path out of
    source control. It is not suitable for production; production must set
    DJANGO_ADMIN_PATH explicitly.
    """

    digest = hashlib.sha256((secret_key or "").encode("utf-8")).hexdigest()
    return f"{development_prefix}-{digest[:24]}"


def validate_admin_paths(*paths):
    configured_paths = [path for path in paths if path]
    if len(configured_paths) != len(set(configured_paths)):
        raise ImproperlyConfigured("Configured administrative paths must be unique.")


def resolve_admin_path(
    raw_value,
    *,
    debug,
    secret_key,
    setting_name="DJANGO_ADMIN_PATH",
    development_prefix="dev-admin",
    allow_empty=False,
    allow_legacy_alias=False,
):
    """Normalize and validate an administrative URL path setting.

    Raises ImproperlyConfigured with a message that never includes the supplied
    value, so startup errors cannot leak the secret path.
    """

    value = (raw_value or "").strip()
    if not value:
        if allow_empty:
            return ""
        if debug:
            return derive_development_admin_path(
                secret_key, development_prefix=development_prefix
            )
        raise ImproperlyConfigured(
            f"{setting_name} must be configured when DJANGO_DEBUG is false. "
            "Generate a secure path with the matching admin path command."
        )

    value = value.strip("/")
    if not value:
        raise ImproperlyConfigured(
            f"{setting_name} must be a non-empty single URL path segment."
        )

    is_legacy_alias = allow_legacy_alias and value.lower() in {
        "admin",
        "mini-admin",
    }
    if not is_legacy_alias and (
        len(value) < MIN_ADMIN_PATH_LENGTH or len(value) > MAX_ADMIN_PATH_LENGTH
    ):
        raise ImproperlyConfigured(
            f"{setting_name} must be between "
            f"{MIN_ADMIN_PATH_LENGTH} and {MAX_ADMIN_PATH_LENGTH} characters."
        )

    if value.lower() in RESERVED_ADMIN_PATH_SEGMENTS and not is_legacy_alias:
        raise ImproperlyConfigured(
            f"{setting_name} conflicts with an existing or reserved route."
        )

    if not is_legacy_alias and (".." in value or not _ADMIN_PATH_RE.fullmatch(value)):
        raise ImproperlyConfigured(
            f"{setting_name} must contain only URL-safe characters "
            "(letters, digits, dot, underscore, tilde, hyphen) and must not "
            "contain query strings, fragments or path separators."
        )

    return value


def admin_url_path(admin_path):
    """Return the normalized absolute admin URL prefix, including trailing slash."""

    return f"/{admin_path}/"
