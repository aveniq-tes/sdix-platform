import base64
import hashlib
import secrets
import time

import requests
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import signing
from django.db import IntegrityError

from .constants import MINI_ADMIN_OAUTH_COOKIE_BINDINGS
from .models import MiniAdminIdentity
from .permissions import is_mini_admin_authorized

User = get_user_model()

GOOGLE_AUTHORIZATION_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
GOOGLE_TOKENINFO_ENDPOINT = "https://oauth2.googleapis.com/tokeninfo"
GOOGLE_ISSUERS = frozenset({"accounts.google.com", "https://accounts.google.com"})

OAUTH_COOKIE_NAME, OAUTH_COOKIE_PATH = MINI_ADMIN_OAUTH_COOKIE_BINDINGS[0]
OAUTH_COOKIE_SALT = "apps.mini_admin.oauth.v1"
OAUTH_CLOCK_LEEWAY_SECONDS = 60


class OAuthError(Exception):
    """Raised for any OAuth failure. The code is safe to audit, never display."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _base64url(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def create_pkce_pair():
    verifier = secrets.token_urlsafe(64)
    challenge = _base64url(hashlib.sha256(verifier.encode("ascii")).digest())
    return verifier, challenge


def build_authorization_url(*, state, nonce, code_challenge):
    from urllib.parse import urlencode

    params = {
        "client_id": settings.GOOGLE_OAUTH_CLIENT_ID,
        "redirect_uri": settings.GOOGLE_OAUTH_REDIRECT_URI,
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "nonce": nonce,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "prompt": "select_account",
    }
    return f"{GOOGLE_AUTHORIZATION_ENDPOINT}?{urlencode(params)}"


def issue_oauth_cookie(response, *, state, code_verifier, nonce, next_url):
    payload = {
        "state": state,
        "verifier": code_verifier,
        "nonce": nonce,
        "next": next_url or "",
        "iat": int(time.time()),
    }
    value = signing.dumps(payload, salt=OAUTH_COOKIE_SALT, compress=True)
    response.set_cookie(
        OAUTH_COOKIE_NAME,
        value,
        max_age=settings.MINI_ADMIN_OAUTH_STATE_SECONDS,
        path=OAUTH_COOKIE_PATH,
        secure=settings.MINI_ADMIN_COOKIE_SECURE,
        httponly=True,
        samesite=settings.MINI_ADMIN_COOKIE_SAMESITE,
    )


def clear_oauth_cookie(response):
    for cookie_name, path in MINI_ADMIN_OAUTH_COOKIE_BINDINGS:
        response.delete_cookie(
            cookie_name,
            path=path,
            samesite=settings.MINI_ADMIN_COOKIE_SAMESITE,
        )


def read_oauth_cookie(request):
    raw = request.COOKIES.get(OAUTH_COOKIE_NAME)
    if not raw:
        return None
    try:
        payload = signing.loads(raw, salt=OAUTH_COOKIE_SALT)
    except (signing.BadSignature, ValueError, TypeError):
        return None
    if not isinstance(payload, dict):
        return None

    issued_at = payload.get("iat")
    if not isinstance(issued_at, int):
        return None
    now = int(time.time())
    if issued_at > now + 60:
        return None
    if now - issued_at > settings.MINI_ADMIN_OAUTH_STATE_SECONDS:
        return None
    if not all(
        isinstance(payload.get(key), str)
        for key in ("state", "verifier", "nonce", "next")
    ):
        return None
    return payload


def exchange_code(code, code_verifier):
    data = {
        "code": code,
        "client_id": settings.GOOGLE_OAUTH_CLIENT_ID,
        "client_secret": settings.GOOGLE_OAUTH_CLIENT_SECRET,
        "redirect_uri": settings.GOOGLE_OAUTH_REDIRECT_URI,
        "grant_type": "authorization_code",
        "code_verifier": code_verifier,
    }
    try:
        response = requests.post(
            GOOGLE_TOKEN_ENDPOINT,
            data=data,
            timeout=settings.MINI_ADMIN_GOOGLE_TIMEOUT_SECONDS,
        )
        if response.status_code != 200:
            raise OAuthError("token_exchange_failed")
        payload = response.json()
    except OAuthError:
        raise
    except (requests.RequestException, ValueError):
        raise OAuthError("token_exchange_failed") from None

    if not isinstance(payload, dict) or payload.get("error"):
        raise OAuthError("token_exchange_failed")
    return payload


def _is_verified(value):
    return value is True or str(value).lower() == "true"


def validate_id_token(id_token, *, expected_nonce):
    try:
        response = requests.get(
            GOOGLE_TOKENINFO_ENDPOINT,
            params={"id_token": id_token},
            timeout=settings.MINI_ADMIN_GOOGLE_TIMEOUT_SECONDS,
        )
        if response.status_code != 200:
            raise OAuthError("id_token_invalid")
        claims = response.json()
    except OAuthError:
        raise
    except (requests.RequestException, ValueError):
        raise OAuthError("id_token_validation_failed") from None

    if not isinstance(claims, dict):
        raise OAuthError("id_token_invalid")

    now = int(time.time())
    audience = claims.get("aud")
    if isinstance(audience, list):
        audience_ok = settings.GOOGLE_OAUTH_CLIENT_ID in audience
    else:
        audience_ok = audience == settings.GOOGLE_OAUTH_CLIENT_ID
    if not audience_ok:
        raise OAuthError("id_token_wrong_audience")

    authorized_party = claims.get("azp")
    if authorized_party and authorized_party != settings.GOOGLE_OAUTH_CLIENT_ID:
        raise OAuthError("id_token_wrong_authorized_party")

    if claims.get("iss") not in GOOGLE_ISSUERS:
        raise OAuthError("id_token_wrong_issuer")

    try:
        expires_at = int(claims.get("exp", 0))
        issued_at = int(claims.get("iat", 0))
    except (TypeError, ValueError):
        raise OAuthError("id_token_invalid_timestamps") from None
    if expires_at <= now:
        raise OAuthError("id_token_expired")
    if issued_at > now + OAUTH_CLOCK_LEEWAY_SECONDS:
        raise OAuthError("id_token_issued_in_future")

    nonce = claims.get("nonce")
    if not isinstance(nonce, str) or not secrets.compare_digest(nonce, expected_nonce):
        raise OAuthError("id_token_nonce_mismatch")

    if not _is_verified(claims.get("email_verified")):
        raise OAuthError("email_not_verified")

    subject = claims.get("sub")
    email = claims.get("email")
    if not isinstance(subject, str) or not subject:
        raise OAuthError("id_token_missing_subject")
    if not isinstance(email, str) or "@" not in email:
        raise OAuthError("id_token_missing_email")

    domain = email.rpartition("@")[2].lower()
    if settings.MINI_ADMIN_GOOGLE_ALLOWED_DOMAINS and (
        domain not in settings.MINI_ADMIN_GOOGLE_ALLOWED_DOMAINS
    ):
        raise OAuthError("email_domain_not_allowed")

    return {
        "sub": subject,
        "email": email,
        "email_domain": domain,
    }


def resolve_authorized_user(claims):
    """Map a verified Google identity to an existing, authorized user.

    Never creates users and never grants groups, staff or superuser status.
    """

    subject = claims["sub"]
    email = claims["email"]

    identity = (
        MiniAdminIdentity.objects.select_related("user")
        .filter(google_subject=subject)
        .first()
    )
    if identity is not None:
        user = identity.user
    else:
        matches = list(User.objects.filter(email__iexact=email)[:2])
        if not matches:
            raise OAuthError("user_not_found")
        if len(matches) > 1:
            raise OAuthError("ambiguous_email")
        user = matches[0]

    if not user.is_active:
        raise OAuthError("inactive_user")
    if not is_mini_admin_authorized(user):
        raise OAuthError("not_authorized")

    if identity is not None:
        if identity.email != email:
            identity.email = email
            identity.save(update_fields=["email", "updated_at"])
    else:
        try:
            MiniAdminIdentity.objects.create(
                user=user,
                google_subject=subject,
                email=email,
            )
        except IntegrityError:
            raise OAuthError("identity_conflict") from None

    return user
