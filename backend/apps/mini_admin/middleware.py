import hashlib
import logging
import time

from django.conf import settings
from django.contrib.auth import logout
from django.core.cache import cache
from django.http import HttpResponse, HttpResponseRedirect
from django.urls import reverse

from .auth import read_mini_admin_session, refresh_mini_admin_cookie
from .constants import MINI_ADMIN_COOKIE_NAME, MINI_ADMIN_COOKIE_PATHS

logger = logging.getLogger(__name__)


class MiniAdminAuthMiddleware:
    """Attach the independent mini admin session to mini admin requests.

    The mini admin uses its own signed, path-scoped cookie. It never calls
    django.contrib.auth.login(), so it cannot create a Django Admin session.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.mini_admin_user = None
        request.mini_admin_session = None

        if request.path.startswith(MINI_ADMIN_COOKIE_PATHS):
            session = read_mini_admin_session(request)
            if session is not None:
                request.mini_admin_session = session
                request.mini_admin_user = session.user

        response = self.get_response(request)

        # Slide the idle window only after a validated request. If a view
        # already set or deleted the cookie (login, logout, OAuth), respect it.
        if (
            request.mini_admin_user is not None
            and MINI_ADMIN_COOKIE_NAME not in response.cookies
        ):
            refresh_mini_admin_cookie(response, request.mini_admin_session)

        return response


class DjangoAdminSecurityMiddleware:
    """Apply bounded login throttling and idle/absolute session limits.

    This supplements, but does not replace, Django Admin authentication,
    permissions, CSRF, or the Mini Admin's independent session controls.
    """

    SESSION_STARTED_AT = "_sdix_admin_session_started_at"
    SESSION_LAST_ACTIVITY = "_sdix_admin_session_last_activity"

    def __init__(self, get_response):
        self.get_response = get_response
        self.admin_paths = (f"/{settings.DJANGO_ADMIN_PATH}/",) + (
            (f"/{settings.DJANGO_ADMIN_PREVIOUS_PATH}/",)
            if settings.DJANGO_ADMIN_PREVIOUS_PATH
            else ()
        )
        self.login_paths = tuple(f"{path}login/" for path in self.admin_paths)

    @staticmethod
    def _cache_keys(request):
        address = request.META.get("REMOTE_ADDR", "unknown")
        identifier = (request.POST.get("username") or "").strip().casefold()
        address_fingerprint = hashlib.sha256(address.encode("utf-8")).hexdigest()
        pair_fingerprint = hashlib.sha256(
            f"{address}\0{identifier}".encode("utf-8")
        ).hexdigest()
        return (
            f"sdix:django-admin:login-ip:{address_fingerprint}",
            f"sdix:django-admin:login-pair:{pair_fingerprint}",
        )

    @staticmethod
    def _increment(key, timeout):
        if not cache.add(key, 1, timeout=timeout):
            try:
                cache.incr(key)
            except ValueError:
                cache.add(key, 1, timeout=timeout)

    def _track_failed_login(self, keys):
        try:
            for key in keys:
                self._increment(key, settings.DJANGO_ADMIN_LOGIN_LOCKOUT_SECONDS)
        except Exception:
            return HttpResponse(
                "Administrative sign-in is temporarily unavailable.", status=503
            )
        return None

    @staticmethod
    def _audit_login(request, event_type, user=None):
        try:
            from .audit import record_mini_admin_event

            record_mini_admin_event(
                event_type=event_type,
                actor=user,
                target=user,
                target_type="user" if user is not None else "",
                request=request,
                metadata={"outcome": "allowed" if user is not None else "denied"},
            )
        except Exception:
            logger.exception("Unable to persist a Django Admin login audit event.")

    def __call__(self, request):
        login_attempt = (
            request.method == "POST" and request.path in self.login_paths
        )
        cache_keys = self._cache_keys(request) if login_attempt else ()
        if login_attempt:
            try:
                if any(
                    (cache.get(key) or 0) >= settings.DJANGO_ADMIN_LOGIN_MAX_ATTEMPTS
                    for key in cache_keys
                ):
                    self._audit_login(request, "django_admin_login_locked")
                    return HttpResponse(
                        "Too many sign-in attempts. Try again later.", status=429
                    )
            except Exception:
                return HttpResponse(
                    "Administrative sign-in is temporarily unavailable.", status=503
                )

        response = self.get_response(request)
        if login_attempt:
            if response.status_code == 200:
                self._audit_login(request, "django_admin_login_failed")
                throttle_error = self._track_failed_login(cache_keys)
                if throttle_error is not None:
                    return throttle_error
            elif response.status_code in {301, 302, 303, 307, 308}:
                try:
                    cache.delete_many(cache_keys)
                except Exception:
                    pass

        if not request.path.startswith(self.admin_paths):
            return response

        user = getattr(request, "user", None)
        if not getattr(user, "is_authenticated", False):
            return response

        from .mfa import MFA_SESSION_VERSION_KEY, confirmed_credential_version

        session_version = request.session.get(MFA_SESSION_VERSION_KEY)
        current_version = confirmed_credential_version(user)
        if (
            not isinstance(session_version, int)
            or current_version is None
            or session_version != current_version
        ):
            logout(request)
            return HttpResponseRedirect(reverse("django_admin_mfa_login"))

        if response.status_code >= 400:
            return response

        now = int(time.time())
        started_at = request.session.get(self.SESSION_STARTED_AT, now)
        last_activity = request.session.get(self.SESSION_LAST_ACTIVITY, now)
        session_expired = (
            not isinstance(started_at, int)
            or not isinstance(last_activity, int)
            or now - started_at > settings.DJANGO_ADMIN_SESSION_ABSOLUTE_SECONDS
            or now - last_activity > settings.DJANGO_ADMIN_SESSION_IDLE_SECONDS
        )
        if session_expired:
            logout(request)
            return HttpResponseRedirect(reverse("admin:login"))

        request.session[self.SESSION_STARTED_AT] = started_at
        request.session[self.SESSION_LAST_ACTIVITY] = now
        request.session.set_expiry(settings.DJANGO_ADMIN_SESSION_ABSOLUTE_SECONDS)
        request.session.modified = True
        return response
