import hashlib
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import signing
from django.utils.http import url_has_allowed_host_and_scheme

from .constants import (
    MINI_ADMIN_COOKIE_BINDINGS,
    MINI_ADMIN_COOKIE_NAME,
    MINI_ADMIN_COOKIE_PATH,
    MINI_ADMIN_COOKIE_SALT,
)
from .permissions import is_mini_admin_authorized

User = get_user_model()


@dataclass(frozen=True)
class MiniAdminSession:
    user: object
    issued_at: int
    last_seen: int
    credential_version: int


def password_fingerprint(user):
    """Short fingerprint of the current password hash.

    Changing or resetting the password invalidates every existing mini admin
    cookie without storing the password or the full hash in the cookie.
    """

    return hashlib.sha256((user.password or "").encode("utf-8")).hexdigest()[:16]


def canonical_login_username(identifier):
    """Map a username or unique email address to the backend username.

    ModelBackend authenticates by exact username, so an unambiguous email is
    resolved first. Ambiguous or unknown identifiers are passed through
    unchanged, which still performs the backend's timing-safe failure path.
    """

    identifier = (identifier or "").strip()
    if not identifier:
        return ""

    user = User.objects.filter(username=identifier).only("username").first()
    if user is not None:
        return user.username

    matches = list(
        User.objects.filter(email__iexact=identifier).only("username")[:2]
    )
    if len(matches) == 1:
        return matches[0].username
    return identifier


def safe_next_url(request, candidate):
    """Allow only same-host mini admin redirect targets."""

    candidate = (candidate or "").strip()
    if not candidate or "\\" in candidate or not candidate.startswith("/"):
        return ""
    if not url_has_allowed_host_and_scheme(
        url=candidate,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return ""
    path = urlsplit(candidate).path
    if not path.startswith(MINI_ADMIN_COOKIE_PATH):
        return ""
    return candidate


def _set_mini_admin_cookie(
    response, user, *, credential_version, issued_at, now
):
    payload = {
        "uid": str(user.pk),
        "pw": password_fingerprint(user),
        "mfa": credential_version,
        "iat": issued_at,
        "last": now,
    }
    value = signing.dumps(payload, salt=MINI_ADMIN_COOKIE_SALT, compress=True)
    response.set_cookie(
        MINI_ADMIN_COOKIE_NAME,
        value,
        max_age=max(0, issued_at + settings.MINI_ADMIN_SESSION_ABSOLUTE_SECONDS - now),
        path=MINI_ADMIN_COOKIE_PATH,
        secure=settings.MINI_ADMIN_COOKIE_SECURE,
        httponly=True,
        samesite=settings.MINI_ADMIN_COOKIE_SAMESITE,
    )


def issue_mini_admin_cookie(response, user, *, credential_version):
    now = int(time.time())
    _set_mini_admin_cookie(
        response,
        user,
        credential_version=credential_version,
        issued_at=now,
        now=now,
    )


def refresh_mini_admin_cookie(response, session):
    now = int(time.time())
    _set_mini_admin_cookie(
        response,
        session.user,
        credential_version=session.credential_version,
        issued_at=session.issued_at,
        now=now,
    )


def clear_mini_admin_cookie(response):
    for cookie_name, path in MINI_ADMIN_COOKIE_BINDINGS:
        response.delete_cookie(
            cookie_name,
            path=path,
            samesite=settings.MINI_ADMIN_COOKIE_SAMESITE,
        )


def read_mini_admin_session(request):
    """Validate the signed cookie and return the authorized user, if any."""

    cookie_name = next(
        (
            name
            for name, path in MINI_ADMIN_COOKIE_BINDINGS
            if request.path.startswith(path)
        ),
        None,
    )
    raw = request.COOKIES.get(cookie_name) if cookie_name else None
    if not raw:
        return None

    try:
        payload = signing.loads(raw, salt=MINI_ADMIN_COOKIE_SALT)
    except (signing.BadSignature, ValueError, TypeError):
        return None

    if not isinstance(payload, dict):
        return None

    uid = payload.get("uid")
    stored_fingerprint = payload.get("pw")
    credential_version = payload.get("mfa")
    issued_at = payload.get("iat")
    last_seen = payload.get("last")
    if (
        not isinstance(uid, str)
        or not isinstance(stored_fingerprint, str)
        or not isinstance(credential_version, int)
        or credential_version < 1
        or not isinstance(issued_at, int)
        or not isinstance(last_seen, int)
    ):
        return None

    now = int(time.time())
    if issued_at > now + 60 or last_seen > now + 60:
        return None
    if now - issued_at > settings.MINI_ADMIN_SESSION_ABSOLUTE_SECONDS:
        return None
    if now - last_seen > settings.MINI_ADMIN_SESSION_IDLE_SECONDS:
        return None

    user = User.objects.filter(pk=uid, is_active=True).first()
    if user is None:
        return None
    if not signing.constant_time_compare(
        stored_fingerprint, password_fingerprint(user)
    ):
        return None
    if not is_mini_admin_authorized(user):
        return None

    from .mfa import confirmed_credential_version

    if confirmed_credential_version(user) != credential_version:
        return None

    return MiniAdminSession(
        user=user,
        issued_at=issued_at,
        last_seen=last_seen,
        credential_version=credential_version,
    )
