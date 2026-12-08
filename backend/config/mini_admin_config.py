"""Configuration helpers for the mini admin authentication settings."""

import re
from urllib.parse import urlparse

from django.core.exceptions import ImproperlyConfigured

_DOMAIN_RE = re.compile(
    r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+$"
)


def resolve_positive_int(raw_value, *, setting_name, minimum=1):
    try:
        value = int(raw_value)
    except (TypeError, ValueError):
        raise ImproperlyConfigured(f"{setting_name} must be an integer.") from None
    if value < minimum:
        raise ImproperlyConfigured(f"{setting_name} must be at least {minimum}.")
    return value


def _parse_allowed_domains(raw_value):
    domains = []
    for item in (raw_value or "").split(","):
        domain = item.strip().lower()
        if not domain:
            continue
        if not _DOMAIN_RE.fullmatch(domain):
            raise ImproperlyConfigured(
                "MINI_ADMIN_GOOGLE_ALLOWED_DOMAINS contains an invalid domain."
            )
        domains.append(domain)
    return tuple(dict.fromkeys(domains))


def _validate_redirect_uri(redirect_uri, *, debug, callback_path):
    parsed = urlparse(redirect_uri)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.netloc
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or parsed.path != callback_path
    ):
        raise ImproperlyConfigured(
            "GOOGLE_OAUTH_REDIRECT_URI must match the configured Mini Admin "
            "OAuth callback URL, with no query string or fragment."
        )

    if parsed.scheme != "https":
        is_local = parsed.hostname in {"localhost", "127.0.0.1", "::1"}
        if not (debug and is_local):
            raise ImproperlyConfigured(
                "GOOGLE_OAUTH_REDIRECT_URI must use HTTPS outside local development."
            )

    return redirect_uri


def resolve_google_oauth_config(
    *,
    debug,
    mini_admin_path,
    client_id,
    client_secret,
    redirect_uri,
    enabled_raw,
    allowed_domains_raw,
    timeout_raw,
    state_seconds_raw,
):
    client_id = (client_id or "").strip()
    client_secret = (client_secret or "").strip()
    redirect_uri = (redirect_uri or "").strip()
    enabled_raw = (enabled_raw or "").strip().lower()

    if bool(client_id) != bool(client_secret):
        raise ImproperlyConfigured(
            "GOOGLE_OAUTH_CLIENT_ID and GOOGLE_OAUTH_CLIENT_SECRET must be "
            "configured together."
        )

    if enabled_raw:
        enabled = enabled_raw in {"1", "true", "yes"}
    else:
        enabled = bool(client_id and client_secret)

    if enabled and not (client_id and client_secret):
        raise ImproperlyConfigured(
            "MINI_ADMIN_GOOGLE_ENABLED is true but Google OAuth credentials are "
            "not configured."
        )

    if enabled and not redirect_uri:
        raise ImproperlyConfigured(
            "GOOGLE_OAUTH_REDIRECT_URI must be configured when Google OAuth is "
            "enabled."
        )

    if enabled and redirect_uri:
        redirect_uri = _validate_redirect_uri(
            redirect_uri,
            debug=debug,
            callback_path=f"/{mini_admin_path}/auth/google/callback/",
        )

    return {
        "enabled": enabled,
        "client_id": client_id,
        "client_secret": client_secret,
        "redirect_uri": redirect_uri,
        "allowed_domains": _parse_allowed_domains(allowed_domains_raw),
        "timeout_seconds": resolve_positive_int(
            timeout_raw,
            setting_name="MINI_ADMIN_GOOGLE_TIMEOUT_SECONDS",
        ),
        "state_seconds": resolve_positive_int(
            state_seconds_raw,
            setting_name="MINI_ADMIN_OAUTH_STATE_SECONDS",
        ),
    }
