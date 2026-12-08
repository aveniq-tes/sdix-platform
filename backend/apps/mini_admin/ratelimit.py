import hashlib

from django.conf import settings
from django.core.cache import cache


def _identifier_hash(value):
    return hashlib.sha256((value or "").strip().lower().encode("utf-8")).hexdigest()[:32]


def client_ip(request):
    """Return REMOTE_ADDR only; proxy headers are not trusted for rate limits."""

    return (request.META.get("REMOTE_ADDR") or "").strip() or "unknown"


def _key(scope, request, identifier=""):
    return (
        f"mini-admin:{scope}:{client_ip(request)}:"
        f"{_identifier_hash(identifier)}"
    )


def is_login_locked(request, identifier):
    attempts = cache.get(_key("login", request, identifier), 0)
    return attempts >= settings.MINI_ADMIN_LOGIN_MAX_ATTEMPTS


def register_login_failure(request, identifier):
    key = _key("login", request, identifier)
    timeout = settings.MINI_ADMIN_LOGIN_LOCKOUT_SECONDS
    if cache.add(key, 1, timeout=timeout):
        return 1
    try:
        return cache.incr(key)
    except ValueError:
        # Key expired between add() and incr(); start a fresh window.
        cache.set(key, 1, timeout=timeout)
        return 1


def clear_login_failures(request, identifier):
    cache.delete(_key("login", request, identifier))


def is_oauth_start_limited(request):
    key = _key("oauth-start", request)
    return cache.get(key, 0) >= 30


def register_oauth_start(request):
    key = _key("oauth-start", request)
    if cache.add(key, 1, timeout=600):
        return
    try:
        cache.incr(key)
    except ValueError:
        cache.set(key, 1, timeout=600)
