from urllib.parse import urlencode

from django import forms
from django.conf import settings
from django.contrib import admin
from django.contrib.admin.forms import AdminAuthenticationForm
from django.contrib.auth import login as auth_login
from django.core.exceptions import ValidationError
from django.http import HttpResponseBadRequest, HttpResponseRedirect
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.cache import add_never_cache_headers
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from .audit import record_mini_admin_event
from .auth import issue_mini_admin_cookie, safe_next_url
from .mfa import (
    MFA_SESSION_VERSION_KEY,
    begin_enrollment,
    begin_pre_auth_challenge,
    clear_pre_auth_challenge,
    confirm_enrollment,
    confirmed_credential_version,
    consume_recovery_code,
    get_pre_auth_challenge,
    verify_login_challenge,
)
from .models import AdminMFADevice
from .permissions import is_mini_admin_authorized
from .ratelimit import clear_mfa_failures, is_mfa_locked, register_mfa_failure


class MFAChallengeForm(forms.Form):
    code = forms.CharField(
        label="Authenticator or recovery code",
        max_length=64,
        strip=True,
        widget=forms.TextInput(
            attrs={"autocomplete": "one-time-code", "inputmode": "numeric"}
        ),
    )


class DjangoAdminLoginForm(AdminAuthenticationForm):
    username = forms.CharField(
        label="Username",
        widget=forms.TextInput(
            attrs={"autofocus": True, "autocomplete": "username"}
        ),
    )


def _safe_admin_next_url(request, candidate):
    candidate = (candidate or "").strip()
    if not candidate or "\\" in candidate or not candidate.startswith("/"):
        return ""
    if not url_has_allowed_host_and_scheme(
        url=candidate,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return ""
    path = candidate.split("?", 1)[0].split("#", 1)[0]
    prefixes = {f"/{settings.DJANGO_ADMIN_PATH}/"}
    if settings.DJANGO_ADMIN_PREVIOUS_PATH:
        prefixes.add(f"/{settings.DJANGO_ADMIN_PREVIOUS_PATH}/")
    return candidate if any(path.startswith(prefix) for prefix in prefixes) else ""


def start_mfa_challenge(request, user, surface, *, next_url=""):
    begin_pre_auth_challenge(request, user, surface)
    if surface == "mini_admin":
        challenge_url = reverse("mini_admin:mfa_challenge")
    else:
        challenge_url = reverse("django_admin_mfa_challenge")
    if next_url:
        challenge_url = f"{challenge_url}?{urlencode({'next': next_url})}"
    return HttpResponseRedirect(challenge_url)


def _pre_auth_user(request, surface):
    user = get_pre_auth_challenge(request, surface)
    if user is not None:
        eligible = (
            is_mini_admin_authorized(user)
            if surface == "mini_admin"
            else bool(user.is_active and user.is_staff)
        )
        if eligible:
            return user
        clear_pre_auth_challenge(request)
        record_mini_admin_event(
            event_type="admin_mfa_login_failed",
            actor=user,
            target=user,
            target_type="user",
            request=request,
            metadata={"reason": "first_factor_authorization_changed", "outcome": "denied"},
        )
    if surface == "mini_admin":
        return redirect("mini_admin:login")
    return redirect("django_admin_mfa_login")


def _next_url(request, surface):
    candidate = request.POST.get("next") or request.GET.get("next") or ""
    if surface == "mini_admin":
        return safe_next_url(request, candidate)
    return _safe_admin_next_url(request, candidate)


def _record_completed_login(request, user, surface):
    event_type = "login_success" if surface == "mini_admin" else "django_admin_login_success"
    record_mini_admin_event(
        event_type=event_type,
        actor=user,
        target=user,
        target_type="user",
        request=request,
        metadata={"outcome": "allowed"},
    )


def _complete_login(request, user, surface, *, next_url="", recovery_codes=None):
    credential_version = confirmed_credential_version(user)
    if credential_version is None:
        return HttpResponseBadRequest("A confirmed MFA factor is required.")

    _record_completed_login(request, user, surface)
    clear_pre_auth_challenge(request)
    clear_mfa_failures(request, user, surface)

    if surface == "mini_admin":
        request.session.flush()
        destination = next_url or reverse("mini_admin:dashboard")
        response = (
            render(
                request,
                "mini_admin/mfa_recovery_codes.html",
                {"recovery_codes": recovery_codes, "next": destination},
            )
            if recovery_codes
            else HttpResponseRedirect(destination)
        )
        issue_mini_admin_cookie(
            response,
            user,
            credential_version=credential_version,
        )
    else:
        auth_login(
            request,
            user,
            backend=getattr(user, "backend", None),
        )
        request.session[MFA_SESSION_VERSION_KEY] = credential_version
        request.session.modified = True
        destination = next_url or reverse("admin:index")
        response = (
            render(
                request,
                "admin/mfa_recovery_codes.html",
                {
                    **admin.site.each_context(request),
                    "recovery_codes": recovery_codes,
                    "next": destination,
                    "title": "Save your recovery codes",
                },
            )
            if recovery_codes
            else HttpResponseRedirect(destination)
        )

    add_never_cache_headers(response)
    return response


def _challenge_response(request, surface, *, error="", status=200):
    form = MFAChallengeForm(request.POST or None)
    template = (
        "mini_admin/mfa_challenge.html"
        if surface == "mini_admin"
        else "admin/mfa_challenge.html"
    )
    context = {"form": form, "error": error, "next": _next_url(request, surface)}
    if surface == "django_admin":
        context.update(admin.site.each_context(request))
        context["title"] = "Verify your administrative sign-in"
    response = render(request, template, context, status=status)
    add_never_cache_headers(response)
    return response


def _setup_response(request, surface, *, material=None, error="", status=200):
    template = (
        "mini_admin/mfa_setup.html"
        if surface == "mini_admin"
        else "admin/mfa_setup.html"
    )
    context = {
        "material": material,
        "error": error,
        "next": _next_url(request, surface),
    }
    if surface == "django_admin":
        context.update(admin.site.each_context(request))
        context["title"] = "Set up administrative MFA"
    response = render(request, template, context, status=status)
    add_never_cache_headers(response)
    return response


@never_cache
@require_http_methods(["GET", "POST"])
@sensitive_post_parameters("password")
def django_admin_login(request):
    next_url = _safe_admin_next_url(
        request,
        request.POST.get("next") or request.GET.get("next") or "",
    )
    if request.user.is_authenticated:
        return HttpResponseRedirect(next_url or reverse("admin:index"))

    form = DjangoAdminLoginForm(request, data=request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.get_user()
        record_mini_admin_event(
            event_type="django_admin_primary_success",
            actor=user,
            target=user,
            target_type="user",
            request=request,
            metadata={"outcome": "allowed"},
        )
        response = start_mfa_challenge(
            request,
            user,
            "django_admin",
            next_url=next_url,
        )
        return response

    context = {
        **admin.site.each_context(request),
        "form": form,
        "title": "Sign in",
        "next": next_url,
        "site_header": admin.site.site_header,
        "site_title": admin.site.site_title,
    }
    response = render(request, "admin/mfa_login.html", context)
    add_never_cache_headers(response)
    return response


@never_cache
@require_http_methods(["GET", "POST"])
@sensitive_post_parameters("code")
def mini_admin_mfa_challenge(request):
    return _mfa_challenge(request, "mini_admin")


@never_cache
@require_http_methods(["GET", "POST"])
@sensitive_post_parameters("code")
def django_admin_mfa_challenge(request):
    return _mfa_challenge(request, "django_admin")


def _mfa_challenge(request, surface):
    user = _pre_auth_user(request, surface)
    if not hasattr(user, "pk"):
        return user
    device = AdminMFADevice.objects.filter(user=user).first()
    if device is None or device.state != AdminMFADevice.State.CONFIRMED:
        return _setup_response(request, surface)

    next_url = _next_url(request, surface)
    if request.method == "GET":
        return _challenge_response(request, surface)
    if is_mfa_locked(request, user, surface):
        record_mini_admin_event(
            event_type="admin_mfa_login_locked",
            actor=user,
            target=user,
            target_type="user",
            request=request,
            metadata={"reason": "rate_limited", "outcome": "denied"},
        )
        return _challenge_response(
            request,
            surface,
            error="Too many verification attempts. Please try again later.",
            status=429,
        )

    form = MFAChallengeForm(request.POST)
    if not form.is_valid():
        return _challenge_response(
            request,
            surface,
            error="Enter a valid authenticator or recovery code.",
            status=400,
        )
    code = form.cleaned_data["code"]
    normalized_code_length = len(
        "".join(character for character in code.strip().lower() if character.isalnum())
    )
    if normalized_code_length == 32:
        verified = consume_recovery_code(user, code, request=request)
        used_recovery_code = verified
    else:
        verified = verify_login_challenge(user, code, request=request)
        used_recovery_code = False
    if not verified:
        register_mfa_failure(request, user, surface)
        return _challenge_response(
            request,
            surface,
            error="The verification code was not accepted.",
            status=400,
        )
    response = _complete_login(
        request,
        user,
        surface,
        next_url=next_url,
    )
    if used_recovery_code:
        response["X-SDIX-MFA-Recovery-Used"] = "true"
    return response


@never_cache
@require_http_methods(["GET", "POST"])
@sensitive_post_parameters("code")
def mini_admin_mfa_setup(request):
    return _mfa_setup(request, "mini_admin")


@never_cache
@require_http_methods(["GET", "POST"])
@sensitive_post_parameters("code")
def django_admin_mfa_setup(request):
    return _mfa_setup(request, "django_admin")


def _mfa_setup(request, surface):
    user = _pre_auth_user(request, surface)
    if not hasattr(user, "pk"):
        return user
    device = AdminMFADevice.objects.filter(user=user).first()
    if device is not None and device.state == AdminMFADevice.State.CONFIRMED:
        return _redirect_to_challenge(surface, _next_url(request, surface))
    if request.method == "GET":
        return _setup_response(request, surface)

    next_url = _next_url(request, surface)
    action = (request.POST.get("action") or "").strip()
    if action == "begin":
        material = begin_enrollment(user, request=request)
        return _setup_response(request, surface, material=material)
    if action != "confirm":
        return HttpResponseBadRequest("Unknown MFA enrollment action.")
    if is_mfa_locked(request, user, surface):
        record_mini_admin_event(
            event_type="admin_mfa_enrollment_locked",
            actor=user,
            target=user,
            target_type="user",
            request=request,
            metadata={"reason": "rate_limited", "outcome": "denied"},
        )
        return _setup_response(
            request,
            surface,
            error="Too many verification attempts. Please try again later.",
            status=429,
        )

    try:
        recovery_codes = confirm_enrollment(
            user,
            request.POST.get("code", ""),
            request=request,
        )
    except ValidationError:
        return _setup_response(
            request,
            surface,
            error="Start an enrollment before confirming the code.",
            status=400,
        )
    if recovery_codes is None:
        register_mfa_failure(request, user, surface)
        return _setup_response(
            request,
            surface,
            error="The confirmation code was not accepted. Restart setup if needed.",
            status=400,
        )

    return _complete_login(
        request,
        user,
        surface,
        next_url=next_url,
        recovery_codes=recovery_codes,
    )


def _redirect_to_challenge(surface, next_url):
    url = (
        reverse("mini_admin:mfa_challenge")
        if surface == "mini_admin"
        else reverse("django_admin_mfa_challenge")
    )
    if next_url:
        url = f"{url}?{urlencode({'next': next_url})}"
    return HttpResponseRedirect(url)