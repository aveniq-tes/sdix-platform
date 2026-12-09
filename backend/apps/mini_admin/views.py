import csv
import secrets

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.forms import PasswordChangeForm
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import HttpResponse, HttpResponseBadRequest, HttpResponseRedirect
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.cache import add_never_cache_headers
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .audit import record_mini_admin_event
from .auth import (
    canonical_login_username,
    clear_mini_admin_cookie,
    issue_mini_admin_cookie,
    safe_next_url,
)
from .constants import (
    MINI_ADMIN_ACCESS_GROUP,
    MINI_ADMIN_MANAGER_GROUP,
)
from .decorators import mini_admin_manager_required, mini_admin_required
from .forms import MiniAdminLoginForm, MiniAdminUserSearchForm
from .google_oauth import (
    OAuthError,
    build_authorization_url,
    clear_oauth_cookie,
    create_pkce_pair,
    exchange_code,
    issue_oauth_cookie,
    read_oauth_cookie,
    resolve_authorized_user,
    validate_id_token,
)
from .models import AdminMFADevice, MiniAdminAuditLog, MiniAdminIdentity
from .mfa import MFA_RESET_REASONS
from .mfa_views import start_mfa_challenge
from .permissions import (
    can_manage_target,
    can_open_django_admin,
    is_full_django_admin_member,
    is_mini_admin_authorized,
    is_mini_admin_manager,
)
from .services import apply_mini_admin_user_action
from .ratelimit import (
    clear_login_failures,
    is_login_locked,
    is_oauth_start_limited,
    register_login_failure,
    register_oauth_start,
)

User = get_user_model()


def _audit(event_type, *, actor=None, target=None, target_type="", request=None, metadata=None):
    record_mini_admin_event(
        event_type=event_type,
        actor=actor,
        target=target,
        target_type=target_type,
        request=request,
        metadata=metadata,
    )


def _page_context(request, section, **extra):
    context = {
        "active_section": section,
        "mini_admin_user": request.mini_admin_user,
        "is_manager": is_mini_admin_manager(request.mini_admin_user),
        "can_open_admin": can_open_django_admin(request.mini_admin_user),
        "full_admin_group_member": is_full_django_admin_member(request.mini_admin_user),
    }
    context.update(extra)
    return context


@never_cache
@require_http_methods(["GET", "POST"])
@sensitive_post_parameters("password")
def login_view(request):
    if request.mini_admin_user is not None:
        return redirect("mini_admin:dashboard")

    form = MiniAdminLoginForm(request.POST or None)
    error = None
    next_url = safe_next_url(
        request,
        request.POST.get("next") or request.GET.get("next") or "",
    )

    if request.method == "POST":
        submitted_identifier = (request.POST.get("identifier") or "").strip()
        if is_login_locked(request, submitted_identifier):
            _audit(
                "login_locked",
                request=request,
                metadata={"reason": "rate_limited", "outcome": "denied"},
            )
            error = "Too many failed attempts. Please try again later."
        elif form.is_valid():
            identifier = form.cleaned_data["identifier"]
            password = form.cleaned_data["password"]
            username = canonical_login_username(identifier)
            user = authenticate(request, username=username, password=password)
            if user is None:
                register_login_failure(request, submitted_identifier)
                _audit(
                    "login_failed",
                    request=request,
                    metadata={"reason": "invalid_credentials", "outcome": "denied"},
                )
                error = "Invalid username or password."
            elif not is_mini_admin_authorized(user):
                clear_login_failures(request, submitted_identifier)
                _audit(
                    "login_denied",
                    actor=user,
                    target=user,
                    target_type="user",
                    request=request,
                    metadata={"reason": "no_mini_admin_access", "outcome": "denied"},
                )
                error = "Invalid username or password."
            else:
                clear_login_failures(request, submitted_identifier)
                _audit(
                    "login_primary_success",
                    actor=user,
                    target=user,
                    target_type="user",
                    request=request,
                    metadata={"outcome": "allowed", "factor": "password"},
                )
                return start_mfa_challenge(
                    request,
                    user,
                    "mini_admin",
                    next_url=next_url,
                )
        else:
            error = "Enter your username or email and password."

    response = render(
        request,
        "mini_admin/login.html",
        {
            "form": form,
            "error": error,
            "next": next_url,
            "google_enabled": settings.MINI_ADMIN_GOOGLE_ENABLED,
            "active_section": "",
        },
    )
    add_never_cache_headers(response)
    return response


@require_POST
def logout_view(request):
    user = request.mini_admin_user
    if user is not None:
        _audit(
            "logout",
            actor=user,
            target=user,
            target_type="user",
            request=request,
            metadata={"outcome": "allowed"},
        )
    response = redirect("mini_admin:login")
    clear_mini_admin_cookie(response)
    return response


@never_cache
@mini_admin_required
@require_GET
def dashboard(request):
    from .dashboard_analytics import build_dashboard_summary

    summary = build_dashboard_summary()
    context = _page_context(
        request,
        "overview",
        summary=summary,
        recent_events=summary["recent_admin_events"],
    )
    return render(request, "mini_admin/dashboard.html", context)


def _analytics_csv_response(analytics):
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = (
        f'attachment; filename="sdix-analytics-{analytics["date_from"]}-'
        f'{analytics["date_to"]}.csv"'
    )
    report = csv.writer(response)
    report.writerow(["SDIX Analytics", analytics["date_from"], analytics["date_to"]])
    report.writerow(["Metric", "Selected period", "Previous period", "Change"])
    for row in analytics["comparison"]:
        report.writerow([row["label"], row["current"], row["previous"], row["change"]])
    report.writerow([])
    report.writerow(["Date bucket", "Users", "Organizations", "Datasets", "Artifacts", "Inspections", "Audit events", "Research projects"])
    for row in analytics["daily"]:
        report.writerow(
            [
                row["date"].isoformat(),
                row["users"],
                row["organizations"],
                row["datasets"],
                row["artifacts"],
                row["inspection_runs"],
                row["audit_events"],
                row["research_projects"],
            ]
        )
    return response


@never_cache
@mini_admin_manager_required
@require_GET
def analytics(request):
    from .dashboard_analytics import DashboardFilterError, build_dashboard_analytics

    analytics_data = None
    error = ""
    try:
        analytics_data = build_dashboard_analytics(
            start=request.GET.get("start"),
            end=request.GET.get("end"),
            granularity=request.GET.get("granularity", "day"),
            compare=request.GET.get("compare") != "0",
        )
    except DashboardFilterError as exception:
        error = str(exception)

    if request.GET.get("format") == "csv":
        if analytics_data is None:
            return HttpResponseBadRequest(error)
        return _analytics_csv_response(analytics_data)

    drilldowns = {
        "users": reverse("mini_admin:users"),
        "organizations": reverse("mini_admin:organizations"),
        "activity": reverse("mini_admin:activity"),
    }
    context = _page_context(
        request,
        "analytics",
        analytics=analytics_data,
        analytics_error=error,
        drilldowns=drilldowns,
    )
    return render(request, "mini_admin/analytics.html", context)


@never_cache
def django_admin_analytics(request):
    from django.contrib import admin
    from django.contrib.auth import get_user_model
    from django.urls import NoReverseMatch, reverse

    from apps.audit.models import AuditEvent
    from apps.organizations.models import Organization

    from .dashboard_analytics import (
        DashboardFilterError,
        build_dashboard_analytics,
        has_platform_analytics_permission,
    )

    if not has_platform_analytics_permission(request.user):
        raise PermissionDenied

    analytics_data = None
    error = ""
    try:
        analytics_data = build_dashboard_analytics(
            start=request.GET.get("start"),
            end=request.GET.get("end"),
            granularity=request.GET.get("granularity", "day"),
            compare=request.GET.get("compare") != "0",
        )
    except DashboardFilterError as exception:
        error = str(exception)

    if request.GET.get("format") == "csv":
        if analytics_data is None:
            return HttpResponseBadRequest(error)
        return _analytics_csv_response(analytics_data)

    context = admin.site.each_context(request)
    drilldowns = {}
    for key, model in (
        ("users", get_user_model()),
        ("organizations", Organization),
        ("activity", AuditEvent),
    ):
        permission = f"{model._meta.app_label}.view_{model._meta.model_name}"
        if request.user.has_perm(permission) and admin.site.is_registered(model):
            try:
                drilldowns[key] = reverse(
                    f"admin:{model._meta.app_label}_{model._meta.model_name}_changelist"
                )
            except NoReverseMatch:
                continue
    context.update(
        {
            "title": "Analytics & Intelligence",
            "analytics": analytics_data,
            "analytics_error": error,
            "drilldowns": drilldowns,
        }
    )
    return render(request, "admin/analytics.html", context)


def _access_flags(user):
    names = {group.name for group in user.groups.all()}
    return {
        "has_access": MINI_ADMIN_ACCESS_GROUP in names,
        "is_manager": MINI_ADMIN_MANAGER_GROUP in names,
    }


@never_cache
@mini_admin_required
@require_GET
def users(request):
    form = MiniAdminUserSearchForm(request.GET or None)
    queryset = User.objects.prefetch_related("groups").order_by("username")

    if form.is_valid():
        query = (form.cleaned_data.get("q") or "").strip()
        status = form.cleaned_data.get("status") or ""
        if query:
            queryset = queryset.filter(
                Q(username__icontains=query)
                | Q(email__icontains=query)
                | Q(first_name__icontains=query)
                | Q(last_name__icontains=query)
            )
        if status == "active":
            queryset = queryset.filter(is_active=True)
        elif status == "inactive":
            queryset = queryset.filter(is_active=False)

    paginator = Paginator(queryset, 25)
    page = paginator.get_page(request.GET.get("page"))
    for user in page.object_list:
        user.access_flags = _access_flags(user)

    context = _page_context(
        request,
        "users",
        form=form,
        page=page,
        paginator=paginator,
    )
    return render(request, "mini_admin/users.html", context)


@never_cache
@mini_admin_required
@require_GET
def user_detail(request, pk):
    target = get_object_or_404(
        User.objects.prefetch_related("groups"), pk=pk
    )
    actor = request.mini_admin_user
    context = _page_context(
        request,
        "users",
        target_user=target,
        target_access=_access_flags(target),
        target_memberships=target.sdix_memberships.select_related(
            "organization"
        ).order_by("organization__name"),
        target_identity=MiniAdminIdentity.objects.filter(user=target).first(),
        target_mfa_device=AdminMFADevice.objects.filter(user=target).first(),
        target_events=MiniAdminAuditLog.objects.filter(
            target_type="user", target_id=str(target.pk)
        ).select_related("actor")[:10],
        can_manage_target=can_manage_target(actor, target),
    )
    return render(request, "mini_admin/user_detail.html", context)


USER_ACTIONS = {
    "activate": "user_activated",
    "deactivate": "user_deactivated",
    "grant_access": "access_granted",
    "revoke_access": "access_revoked",
    "reset_mfa": "admin_mfa_reset",
}


@never_cache
@mini_admin_manager_required
@require_POST
def user_action(request, pk):
    action = (request.POST.get("action") or "").strip()
    if action not in USER_ACTIONS:
        return HttpResponseBadRequest("Unknown action.")
    reason = (request.POST.get("reason") or "").strip()
    if action == "reset_mfa" and reason not in MFA_RESET_REASONS:
        return HttpResponseBadRequest("Select an approved reason to reset MFA.")

    target = get_object_or_404(User, pk=pk)
    actor = request.mini_admin_user
    if not can_manage_target(actor, target):
        return render(
            request,
            "mini_admin/403.html",
            _page_context(
                request,
                "users",
                message="You cannot change this account.",
            ),
            status=403,
        )

    if action == "activate":
        message = f"{target.username} was activated."
    elif action == "deactivate":
        message = f"{target.username} was deactivated."
    elif action == "grant_access":
        message = f"Mini admin access granted to {target.username}."
    elif action == "reset_mfa":
        message = f"Administrative MFA was reset for {target.username}."
    else:
        message = f"Mini admin access revoked from {target.username}."

    target = apply_mini_admin_user_action(
        actor=actor,
        target=target,
        action=action,
        request=request,
        reason=reason,
    )
    messages.success(request, message)
    return redirect("mini_admin:user_detail", pk=target.pk)


@never_cache
@mini_admin_required
@require_GET
def organizations(request):
    from apps.organizations.models import Organization

    queryset = Organization.objects.annotate(
        active_member_count=Count(
            "memberships",
            filter=Q(memberships__is_active=True),
            distinct=True,
        ),
        dataset_count=Count("datasets", distinct=True),
        project_count=Count("research_projects", distinct=True),
    ).order_by("name")

    paginator = Paginator(queryset, 25)
    page = paginator.get_page(request.GET.get("page"))
    context = _page_context(
        request,
        "organizations",
        page=page,
        paginator=paginator,
    )
    return render(request, "mini_admin/organizations.html", context)


@never_cache
@mini_admin_required
@require_GET
def organization_detail(request, pk):
    from apps.organizations.models import Organization

    organization = get_object_or_404(Organization, pk=pk)
    context = _page_context(
        request,
        "organizations",
        organization=organization,
        memberships=organization.memberships.select_related("user").order_by(
            "role", "user__username"
        ),
        dataset_count=organization.datasets.count(),
        project_count=organization.research_projects.count(),
        audit_event_count=organization.audit_events.count(),
    )
    return render(request, "mini_admin/organization_detail.html", context)


def _first_serializer_error(errors):
    for field, messages in errors.items():
        if isinstance(messages, (list, tuple)) and messages:
            return f"{field.replace('_', ' ').title()}: {messages[0]}"
        return f"{field.replace('_', ' ').title()}: {messages}"
    return "Invalid analytics filters."


@never_cache
@mini_admin_manager_required
@require_GET
def organization_analytics(request, pk):
    from apps.analytics.definitions import (
        ANALYTICS_PURPOSES,
        ATTENTION_METRIC_ORDER,
        DATA_QUALITY_METRIC_ORDER,
        DEFAULT_GRANULARITY,
        DEFAULT_PURPOSE,
        METRIC_DEFINITIONS,
        READINESS_DATA_QUALITY_METRIC_ORDER,
        READINESS_SUMMARY_METRIC_ORDER,
        SUMMARY_METRIC_ORDER,
        TRUST_COVERAGE_METRIC_ORDER,
        TRUST_DATA_QUALITY_METRIC_ORDER,
        TRUST_SUMMARY_METRIC_ORDER,
    )
    from apps.analytics.readiness import build_readiness_analytics
    from apps.analytics.serializers import AnalyticsQuerySerializer
    from apps.analytics.services import build_intake_analytics
    from apps.analytics.trust import build_trust_analytics
    from apps.organizations.models import Organization

    def metric_cards(order, values):
        return [
            {
                "id": metric_id,
                "label": METRIC_DEFINITIONS[metric_id]["label"],
                "unit": METRIC_DEFINITIONS[metric_id]["unit"],
                "value": values.get(metric_id, 0),
            }
            for metric_id in order
        ]

    organization = get_object_or_404(Organization, pk=pk)
    analytics_data = None
    readiness_data = None
    trust_data = None
    summary_cards = []
    attention_cards = []
    data_quality_cards = []
    readiness_cards = []
    readiness_data_quality_cards = []
    trust_cards = []
    trust_coverage_cards = []
    trust_data_quality_cards = []
    error = ""
    serializer = AnalyticsQuerySerializer(data=request.GET)
    if serializer.is_valid():
        filters = serializer.validated_data
        analytics_data = build_intake_analytics(
            organization=organization, **filters
        )
        readiness_data = build_readiness_analytics(
            organization=organization, **filters
        )
        trust_data = build_trust_analytics(
            organization=organization, **filters
        )
        summary_cards = metric_cards(
            SUMMARY_METRIC_ORDER, analytics_data["summary"]
        )
        attention_cards = metric_cards(
            ATTENTION_METRIC_ORDER, analytics_data["attention"]
        )
        data_quality_cards = metric_cards(
            DATA_QUALITY_METRIC_ORDER, analytics_data["data_quality"]
        )
        readiness_cards = metric_cards(
            READINESS_SUMMARY_METRIC_ORDER, readiness_data["summary"]
        )
        readiness_data_quality_cards = metric_cards(
            READINESS_DATA_QUALITY_METRIC_ORDER,
            readiness_data["data_quality"],
        )
        trust_cards = metric_cards(
            TRUST_SUMMARY_METRIC_ORDER, trust_data["summary"]
        )
        trust_coverage_cards = metric_cards(
            TRUST_COVERAGE_METRIC_ORDER, trust_data["coverage"]
        )
        trust_data_quality_cards = metric_cards(
            TRUST_DATA_QUALITY_METRIC_ORDER, trust_data["data_quality"]
        )
    else:
        error = _first_serializer_error(serializer.errors)

    context = _page_context(
        request,
        "organizations",
        organization=organization,
        analytics=analytics_data,
        readiness=readiness_data,
        trust=trust_data,
        analytics_error=error,
        summary_cards=summary_cards,
        attention_cards=attention_cards,
        data_quality_cards=data_quality_cards,
        readiness_cards=readiness_cards,
        readiness_data_quality_cards=readiness_data_quality_cards,
        trust_cards=trust_cards,
        trust_coverage_cards=trust_coverage_cards,
        trust_data_quality_cards=trust_data_quality_cards,
        purposes=ANALYTICS_PURPOSES.items(),
        selected_purpose=(
            analytics_data["purpose"]
            if analytics_data
            else request.GET.get("purpose") or DEFAULT_PURPOSE
        ),
        selected_start=(
            analytics_data["date_from"]
            if analytics_data
            else request.GET.get("start", "")
        ),
        selected_end=(
            analytics_data["date_to"]
            if analytics_data
            else request.GET.get("end", "")
        ),
        selected_granularity=(
            analytics_data["granularity"]
            if analytics_data
            else request.GET.get("granularity") or DEFAULT_GRANULARITY
        ),
    )
    return render(
        request, "mini_admin/organization_analytics.html", context
    )


@never_cache
@mini_admin_required
@require_GET
def activity(request):
    from apps.audit.models import AuditEvent

    queryset = MiniAdminAuditLog.objects.select_related("actor").order_by(
        "-created_at"
    )
    paginator = Paginator(queryset, 50)
    page = paginator.get_page(request.GET.get("page"))
    context = _page_context(
        request,
        "activity",
        page=page,
        paginator=paginator,
        platform_events=AuditEvent.objects.select_related(
            "organization", "actor"
        )[:25],
    )
    return render(request, "mini_admin/activity.html", context)


@never_cache
@mini_admin_required
@require_GET
def settings_view(request):
    user = request.mini_admin_user
    context = _page_context(
        request,
        "settings",
        account=user,
        account_groups=user.groups.order_by("name"),
        account_identity=MiniAdminIdentity.objects.filter(user=user).first(),
    )
    return render(request, "mini_admin/settings.html", context)


@never_cache
@mini_admin_required
@require_http_methods(["GET", "POST"])
@sensitive_post_parameters("old_password", "new_password1", "new_password2")
def password_change(request):
    user = request.mini_admin_user
    form = PasswordChangeForm(user, request.POST or None)
    if request.method == "POST" and form.is_valid():
        form.save()
        _audit(
            "password_changed",
            actor=user,
            target=user,
            target_type="user",
            request=request,
            metadata={"outcome": "allowed"},
        )
        messages.success(
            request,
            "Password changed. Other mini admin sessions were signed out.",
        )
        response = redirect("mini_admin:settings")
        issue_mini_admin_cookie(
            response,
            user,
            credential_version=request.mini_admin_session.credential_version,
        )
        return response

    context = _page_context(
        request,
        "settings",
        form=form,
    )
    return render(request, "mini_admin/password_change.html", context)


@never_cache
@require_GET
def google_start(request):
    if not settings.MINI_ADMIN_GOOGLE_ENABLED:
        messages.error(request, "Google sign-in is not configured.")
        return redirect("mini_admin:login")

    if is_oauth_start_limited(request):
        _audit(
            "oauth_failed",
            request=request,
            metadata={
                "provider": "google",
                "reason": "rate_limited",
                "outcome": "denied",
            },
        )
        messages.error(request, "Too many sign-in attempts. Please try again later.")
        return redirect("mini_admin:login")

    register_oauth_start(request)
    state = secrets.token_urlsafe(32)
    code_verifier, code_challenge = create_pkce_pair()
    nonce = secrets.token_urlsafe(32)
    next_url = safe_next_url(request, request.GET.get("next") or "")

    response = HttpResponseRedirect(
        build_authorization_url(
            state=state,
            nonce=nonce,
            code_challenge=code_challenge,
        )
    )
    issue_oauth_cookie(
        response,
        state=state,
        code_verifier=code_verifier,
        nonce=nonce,
        next_url=next_url,
    )
    return response


@never_cache
@require_GET
def google_callback(request):
    if not settings.MINI_ADMIN_GOOGLE_ENABLED:
        response = redirect("mini_admin:login")
        clear_oauth_cookie(response)
        return response

    oauth_state = read_oauth_cookie(request)
    if oauth_state is None:
        _audit(
            "oauth_failed",
            request=request,
            metadata={
                "provider": "google",
                "reason": "missing_or_expired_state",
                "outcome": "denied",
            },
        )
        messages.error(request, "Google sign-in expired. Please start again.")
        response = redirect("mini_admin:login")
        clear_oauth_cookie(response)
        return response

    def fail(reason):
        _audit(
            "oauth_failed",
            request=request,
            metadata={
                "provider": "google",
                "reason": reason,
                "outcome": "denied",
            },
        )
        messages.error(
            request,
            "Google sign-in could not be completed. "
            "Contact an administrator if this continues.",
        )
        response = redirect("mini_admin:login")
        clear_oauth_cookie(response)
        return response

    if request.GET.get("error"):
        return fail("access_denied")

    state = request.GET.get("state") or ""
    if not state or not secrets.compare_digest(state, oauth_state["state"]):
        return fail("state_mismatch")

    code = request.GET.get("code") or ""
    if not code:
        return fail("missing_code")

    try:
        tokens = exchange_code(code, oauth_state["verifier"])
        id_token = tokens.get("id_token")
        if not isinstance(id_token, str) or not id_token:
            raise OAuthError("missing_id_token")
        claims = validate_id_token(id_token, expected_nonce=oauth_state["nonce"])
        user = resolve_authorized_user(claims)
    except OAuthError as exc:
        return fail(exc.code)

    _audit(
        "oauth_primary_success",
        actor=user,
        target=user,
        target_type="user",
        request=request,
        metadata={
            "provider": "google",
            "email_domain": claims.get("email_domain", ""),
            "outcome": "allowed",
        },
    )

    target = safe_next_url(request, oauth_state.get("next") or "")
    _audit(
        "login_primary_success",
        actor=user,
        target=user,
        target_type="user",
        request=request,
        metadata={"outcome": "allowed", "factor": "google_oauth"},
    )
    response = start_mfa_challenge(
        request,
        user,
        "mini_admin",
        next_url=target or reverse("mini_admin:dashboard"),
    )
    clear_oauth_cookie(response)
    return response
