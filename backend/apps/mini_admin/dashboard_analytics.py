import hashlib
import json
import math
import uuid
from datetime import date, datetime, time, timedelta

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import connection
from django.db.models import Avg, Count, DurationField, ExpressionWrapper, F, Q, Sum
from django.db.models.functions import TruncDate, TruncMonth, TruncWeek, TruncYear
from django.utils import timezone
from django.utils.dateparse import parse_date

from apps.audit.models import AuditEvent
from apps.datasets.models import Dataset, DatasetVersion
from apps.inspection.models import InspectionRun
from apps.intake.models import Artifact
from apps.organizations.models import Membership, Organization
from apps.projects.models import ResearchProject

from .constants import (
    FULL_DJANGO_ADMIN_GROUP,
    MINI_ADMIN_ACCESS_GROUP,
    MINI_ADMIN_MANAGER_GROUP,
)
from .models import MiniAdminAuditLog

User = get_user_model()
MAX_ANALYTICS_RANGE_DAYS_BY_GRANULARITY = {
    "day": 366,
    "week": 1464,
    "month": 3660,
    "year": 3660,
}
GRANULARITIES = ("day", "week", "month", "year")
SUCCESSFUL_LOGIN_EVENTS = ("login_success", "django_admin_login_success")
FAILED_LOGIN_EVENTS = (
    "login_failed",
    "login_denied",
    "login_locked",
    "django_admin_login_failed",
)


class DashboardFilterError(ValueError):
    pass


def _resolve_date_range(start_value, end_value, *, granularity="day", today=None):
    if granularity not in GRANULARITIES:
        raise DashboardFilterError("Choose a valid reporting interval.")
    today = today or timezone.localdate()
    start_date = parse_date(start_value) if start_value else None
    end_date = parse_date(end_value) if end_value else None
    if start_value and start_date is None:
        raise DashboardFilterError("Enter a valid start date.")
    if end_value and end_date is None:
        raise DashboardFilterError("Enter a valid end date.")
    end_date = end_date or today
    if start_date is None:
        if granularity == "year":
            start_date = date(end_date.year - 4, 1, 1)
        else:
            default_days = {"day": 30, "week": 84, "month": 365}[granularity]
            start_date = end_date - timedelta(days=default_days - 1)
    if start_date > end_date:
        raise DashboardFilterError("The start date must not be after the end date.")
    max_days = MAX_ANALYTICS_RANGE_DAYS_BY_GRANULARITY[granularity]
    if (end_date - start_date).days + 1 > max_days:
        raise DashboardFilterError(
            f"Choose a date range of at most {max_days} days for this interval."
        )
    return start_date, end_date


def _datetime_bounds(start_date, end_date):
    current_tz = timezone.get_current_timezone()
    start = timezone.make_aware(datetime.combine(start_date, time.min), current_tz)
    end = timezone.make_aware(
        datetime.combine(end_date + timedelta(days=1), time.min), current_tz
    )
    return start, end


def _bucket_start(value, granularity):
    if granularity == "week":
        return value - timedelta(days=value.weekday())
    if granularity == "month":
        return value.replace(day=1)
    if granularity == "year":
        return value.replace(month=1, day=1)
    return value


def _next_bucket(value, granularity):
    if granularity == "week":
        return value + timedelta(days=7)
    if granularity == "month":
        if value.month == 12:
            return date(value.year + 1, 1, 1)
        return date(value.year, value.month + 1, 1)
    if granularity == "year":
        return date(value.year + 1, 1, 1)
    return value + timedelta(days=1)


def _period_counts(model, field, start_date, end_date, granularity):
    truncation = {
        "day": TruncDate,
        "week": TruncWeek,
        "month": TruncMonth,
        "year": TruncYear,
    }[granularity]
    start_at, end_at = _datetime_bounds(start_date, end_date)
    rows = (
        model.objects.filter(
            **{f"{field}__gte": start_at, f"{field}__lt": end_at}
        )
        .annotate(bucket=truncation(field))
        .values("bucket")
        .annotate(total=Count("pk"))
        .order_by("bucket")
    )
    return {
        (bucket.date() if isinstance(bucket, datetime) else bucket): row["total"]
        for row in rows
        for bucket in (row["bucket"],)
    }


def _report_buckets(start_date, end_date, granularity):
    current = _bucket_start(start_date, granularity)
    last = _bucket_start(end_date, granularity)
    buckets = []
    while current <= last:
        buckets.append(current)
        current = _next_bucket(current, granularity)
    return buckets


def _points(values):
    if not values:
        return ""
    max_value = max(values) or 1
    last_index = max(len(values) - 1, 1)
    return " ".join(
        f"{round(index * 1000 / last_index)},{100 - round(value * 90 / max_value)}"
        for index, value in enumerate(values)
    )


def _area_points(values):
    if not values:
        return ""
    coordinates = _points(values)
    return f"0,100 {coordinates} 1000,100"


def _choice_breakdown(model, field, choices, *, filters=None, chart="donut"):
    filters = filters or {}
    counts = {
        row[field]: row["total"]
        for row in model.objects.filter(**filters)
        .values(field)
        .annotate(total=Count("pk"))
    }
    entries = [
        {"key": key, "label": label, "total": counts.get(key, 0)}
        for key, label in choices
    ]
    return _decorate_breakdown(entries, chart=chart)


def _decorate_breakdown(entries, *, chart="donut"):
    entries = [dict(entry) for entry in entries]
    total = sum(entry["total"] for entry in entries)
    circumference = 2 * math.pi * 43
    offset = 0.0
    angle = -90.0
    for index, entry in enumerate(entries):
        entry["color_class"] = f"analytics-color-{index % 8 + 1}"
        entry["percentage"] = round(entry["total"] * 100 / total, 1) if total else 0
        if chart == "donut":
            length = circumference * entry["total"] / total if total else 0
            entry["dasharray"] = f"{length:.2f} {circumference - length:.2f}"
            entry["dashoffset"] = f"{-offset:.2f}"
            offset += length
        elif total:
            if entry["total"] == total:
                entry["path"] = (
                    "M 50 2 A 48 48 0 1 1 50 98 "
                    "A 48 48 0 1 1 50 2 Z"
                )
            else:
                next_angle = angle + 360 * entry["total"] / total
                start_x = 50 + 48 * math.cos(math.radians(angle))
                start_y = 50 + 48 * math.sin(math.radians(angle))
                end_x = 50 + 48 * math.cos(math.radians(next_angle))
                end_y = 50 + 48 * math.sin(math.radians(next_angle))
                large_arc = 1 if next_angle - angle > 180 else 0
                entry["path"] = (
                    f"M 50 50 L {start_x:.2f} {start_y:.2f} "
                    f"A 48 48 0 {large_arc} 1 {end_x:.2f} {end_y:.2f} Z"
                )
                angle = next_angle
    return {"total": total, "items": entries}


def _range_count(model, field, start_date, end_date):
    start_at, end_at = _datetime_bounds(start_date, end_date)
    return model.objects.filter(
        **{f"{field}__gte": start_at, f"{field}__lt": end_at}
    ).count()


def build_dashboard_analytics(
    *, start=None, end=None, granularity="day", compare=True
):
    """Return a short-lived cached, database-aggregated analytics report."""

    start_date, end_date = _resolve_date_range(
        start, end, granularity=granularity
    )
    compare = compare not in (False, None, "", "0", "false", "off")
    cache_material = json.dumps(
        [start_date.isoformat(), end_date.isoformat(), granularity, compare],
        separators=(",", ":"),
    )
    cache_key = "mini-admin-analytics-v2:" + hashlib.sha256(
        cache_material.encode("utf-8")
    ).hexdigest()
    try:
        cached = cache.get(cache_key)
    except Exception:
        cached = None
    if cached is not None:
        return cached

    report = _build_dashboard_analytics_report(
        start_date, end_date, granularity=granularity, compare=compare
    )
    try:
        cache.set(cache_key, report, timeout=60)
    except Exception:
        pass
    return report


def _build_dashboard_analytics_report(start_date, end_date, *, granularity, compare):
    start_at, end_at = _datetime_bounds(start_date, end_date)
    buckets = _report_buckets(start_date, end_date, granularity)
    metric_models = {
        "users": (User, "date_joined"),
        "organizations": (Organization, "created_at"),
        "datasets": (Dataset, "created_at"),
        "artifacts": (Artifact, "created_at"),
        "inspection_runs": (InspectionRun, "created_at"),
        "audit_events": (AuditEvent, "created_at"),
        "research_projects": (ResearchProject, "created_at"),
    }
    counts_by_metric = {
        key: _period_counts(model, field, start_date, end_date, granularity)
        for key, (model, field) in metric_models.items()
    }

    daily = []
    for bucket in buckets:
        entry = {
            "date": bucket,
            "label": bucket.strftime(
                "%Y" if granularity == "year" else
                "%b %Y" if granularity == "month" else
                "%b %d"
            ),
        }
        for key, counts in counts_by_metric.items():
            entry[key] = counts.get(bucket, 0)
        daily.append(entry)

    series = {}
    chart_titles = {
        "users": "New user accounts",
        "organizations": "Organizations created",
        "datasets": "Datasets created",
        "artifacts": "Artifacts uploaded",
        "inspection_runs": "Inspection runs",
        "audit_events": "Platform audit events",
        "research_projects": "Research projects",
    }
    chart_colors = {
        "users": "analytics-line-blue",
        "organizations": "analytics-line-violet",
        "datasets": "analytics-line-teal",
        "artifacts": "analytics-line-amber",
        "inspection_runs": "analytics-line-green",
        "audit_events": "analytics-line-red",
        "research_projects": "analytics-line-indigo",
    }
    for key in metric_models:
        values = [row[key] for row in daily]
        max_value = max(values) or 1
        last_index = max(len(daily) - 1, 1)
        for index, row in enumerate(daily):
            row[f"{key}_x"] = round(index * 1000 / last_index)
            row[f"{key}_y"] = 100 - round(row[key] * 90 / max_value)
        series[key] = {
            "points": _points(values),
            "area_points": _area_points(values),
            "total": sum(values),
        }
    chart_series = [
        {
            "key": key,
            "title": chart_titles[key],
            "color_class": chart_colors[key],
            "points": series[key]["points"],
            "area_points": series[key]["area_points"],
            "values": [
                {
                    "label": row["label"],
                    "date": row["date"].isoformat(),
                    "value": row[key],
                    "x": row[f"{key}_x"],
                    "y": row[f"{key}_y"],
                }
                for row in daily
            ],
        }
        for key in metric_models
    ]

    artifact_in_range = Artifact.objects.filter(
        created_at__gte=start_at, created_at__lt=end_at
    )
    inspection_in_range = InspectionRun.objects.filter(
        created_at__gte=start_at, created_at__lt=end_at
    )
    artifact_totals = artifact_in_range.aggregate(
        total=Count("pk"),
        bytes_total=Sum("byte_size"),
        failed=Count("pk", filter=Q(state=Artifact.State.FAILED)),
        pending=Count(
            "pk",
            filter=Q(
                state__in=(
                    Artifact.State.UPLOADING,
                    Artifact.State.QUARANTINED,
                    Artifact.State.SCANNING,
                )
            ),
        ),
    )
    inspection_totals = inspection_in_range.aggregate(
        total=Count("pk"),
        failed=Count("pk", filter=Q(state=InspectionRun.State.FAILED)),
        pending=Count(
            "pk",
            filter=Q(
                state__in=(
                    InspectionRun.State.QUEUED,
                    InspectionRun.State.RUNNING,
                )
            ),
        ),
    )
    artifact_states = _choice_breakdown(
        Artifact,
        "state",
        Artifact.State.choices,
        filters={"created_at__gte": start_at, "created_at__lt": end_at},
        chart="donut",
    )
    inspection_states = _choice_breakdown(
        InspectionRun,
        "state",
        InspectionRun.State.choices,
        filters={"created_at__gte": start_at, "created_at__lt": end_at},
        chart="pie",
    )
    dataset_states = _choice_breakdown(
        Dataset,
        "status",
        Dataset.Status.choices,
        filters={"created_at__gte": start_at, "created_at__lt": end_at},
        chart="pie",
    )
    user_states = _choice_breakdown(
        User,
        "is_active",
        ((True, "Active"), (False, "Inactive")),
        filters={"date_joined__gte": start_at, "date_joined__lt": end_at},
        chart="donut",
    )
    membership_roles = _choice_breakdown(
        Membership,
        "role",
        Membership.Role.choices,
        filters={
            "is_active": True,
            "joined_at__gte": start_at,
            "joined_at__lt": end_at,
        },
        chart="pie",
    )
    filtered_admin_events = MiniAdminAuditLog.objects.filter(
        created_at__gte=start_at, created_at__lt=end_at
    )
    successful_admin_login_count = filtered_admin_events.filter(
        event_type__in=SUCCESSFUL_LOGIN_EVENTS
    ).count()
    failed_admin_login_count = filtered_admin_events.filter(
        event_type__in=FAILED_LOGIN_EVENTS
    ).count()
    login_outcomes = _decorate_breakdown(
        [
            {
                "key": "success",
                "label": "Successful admin sign-ins",
                "total": successful_admin_login_count,
            },
            {
                "key": "failed",
                "label": "Failed admin sign-ins",
                "total": failed_admin_login_count,
            },
        ],
        chart="donut",
    )

    period_length = (end_date - start_date).days + 1
    previous_end = start_date - timedelta(days=1)
    previous_start = previous_end - timedelta(days=period_length - 1)
    comparison = []
    if compare:
        for key, label in (
            ("users", "New users"),
            ("organizations", "Organizations created"),
            ("datasets", "Datasets created"),
            ("artifacts", "Artifacts uploaded"),
            ("inspection_runs", "Inspection runs created"),
            ("audit_events", "Platform audit events"),
            ("research_projects", "Research projects created"),
        ):
            model, field = metric_models[key]
            current_value = series[key]["total"]
            previous_value = _range_count(model, field, previous_start, previous_end)
            scale = max(current_value, previous_value, 1)
            comparison.append(
                {
                    "key": key,
                    "label": label,
                    "current": current_value,
                    "previous": previous_value,
                    "change": current_value - previous_value,
                    "current_width": round(current_value * 100 / scale),
                    "previous_width": round(previous_value * 100 / scale),
                }
            )

    completed_runs = InspectionRun.objects.filter(
        state=InspectionRun.State.COMPLETED,
        started_at__gte=start_at,
        started_at__lt=end_at,
        started_at__isnull=False,
        finished_at__isnull=False,
    )
    average_duration = completed_runs.aggregate(
        value=Avg(
            ExpressionWrapper(
                F("finished_at") - F("started_at"),
                output_field=DurationField(),
            )
        )
    )["value"]
    if average_duration is not None:
        average_duration = round(average_duration.total_seconds(), 2)

    return {
        "date_from": start_date.isoformat(),
        "date_to": end_date.isoformat(),
        "granularity": granularity,
        "comparison_from": previous_start.isoformat() if compare else "",
        "comparison_to": previous_end.isoformat() if compare else "",
        "daily": daily,
        "series": series,
        "chart_series": chart_series,
        "comparison": comparison,
        "has_activity": any(
            row[key]
            for row in daily
            for key in metric_models
        ),
        "user_count": User.objects.count(),
        "active_user_count": User.objects.filter(is_active=True).count(),
        "mini_admin_user_count": User.objects.filter(
            groups__name__in=(MINI_ADMIN_ACCESS_GROUP, MINI_ADMIN_MANAGER_GROUP)
        ).distinct().count(),
        "manager_count": User.objects.filter(
            groups__name=MINI_ADMIN_MANAGER_GROUP
        ).distinct().count(),
        "organization_count": Organization.objects.count(),
        "active_membership_count": Membership.objects.filter(is_active=True).count(),
        "dataset_count": Dataset.objects.count(),
        "dataset_version_count": DatasetVersion.objects.count(),
        "project_count": ResearchProject.objects.count(),
        "artifact_count": artifact_totals["total"],
        "artifact_bytes": artifact_totals["bytes_total"] or 0,
        "pending_artifact_count": artifact_totals["pending"],
        "failed_artifact_count": artifact_totals["failed"],
        "inspection_count": inspection_totals["total"],
        "pending_inspection_count": inspection_totals["pending"],
        "failed_inspection_count": inspection_totals["failed"],
        "audit_event_count": series["audit_events"]["total"],
        "successful_admin_login_count": successful_admin_login_count,
        "failed_admin_login_count": failed_admin_login_count,
        "artifact_states": artifact_states,
        "inspection_states": inspection_states,
        "dataset_states": dataset_states,
        "user_states": user_states,
        "membership_roles": membership_roles,
        "login_outcomes": login_outcomes,
        "average_inspection_duration_seconds": average_duration,
        "exchange_analytics_available": False,
        "storage_note": "Based on recorded artifact byte sizes; provider-level usage is not integrated.",
        "recent_security_events": list(
            filtered_admin_events.filter(event_type__in=FAILED_LOGIN_EVENTS)
            .select_related("actor")
            .order_by("-created_at")[:10]
        ),
    }


def build_dashboard_summary():
    """Return a compact operational overview, not the detailed report."""

    now = timezone.now()
    recent_security = MiniAdminAuditLog.objects.filter(
        event_type__in=FAILED_LOGIN_EVENTS,
        created_at__gte=now - timedelta(hours=24),
    )
    artifact_totals = Artifact.objects.aggregate(
        total=Count("pk"),
        pending=Count(
            "pk",
            filter=Q(
                state__in=(
                    Artifact.State.UPLOADING,
                    Artifact.State.QUARANTINED,
                    Artifact.State.SCANNING,
                )
            ),
        ),
        failed=Count("pk", filter=Q(state=Artifact.State.FAILED)),
    )
    inspection_totals = InspectionRun.objects.aggregate(
        pending=Count(
            "pk",
            filter=Q(
                state__in=(InspectionRun.State.QUEUED, InspectionRun.State.RUNNING)
            ),
        ),
        failed=Count("pk", filter=Q(state=InspectionRun.State.FAILED)),
    )

    health = {"database": "available", "cache": "available"}
    try:
        connection.ensure_connection()
    except Exception:
        health["database"] = "unavailable"
    cache_key = f"sdix-admin-health-{uuid.uuid4().hex}"
    try:
        cache.set(cache_key, "ok", timeout=5)
        if cache.get(cache_key) != "ok":
            health["cache"] = "unavailable"
    except Exception:
        health["cache"] = "unavailable"
    finally:
        try:
            cache.delete(cache_key)
        except Exception:
            health["cache"] = "unavailable"

    return {
        "user_count": User.objects.count(),
        "organization_count": Organization.objects.count(),
        "dataset_count": Dataset.objects.count(),
        "artifact_count": artifact_totals["total"],
        "pending_artifact_count": artifact_totals["pending"],
        "failed_artifact_count": artifact_totals["failed"],
        "pending_inspection_count": inspection_totals["pending"],
        "failed_inspection_count": inspection_totals["failed"],
        "security_event_count_24h": recent_security.count(),
        "recent_security_events": list(
            recent_security.select_related("actor").order_by("-created_at")[:5]
        ),
        "recent_admin_events": list(
            MiniAdminAuditLog.objects.select_related("actor").order_by(
                "-created_at"
            )[:8]
        ),
        "health": health,
    }


def has_platform_analytics_permission(user):
    return bool(
        user.is_authenticated
        and user.is_active
        and user.is_staff
        and (
            user.is_superuser
            or user.groups.filter(name=FULL_DJANGO_ADMIN_GROUP).exists()
        )
    )


def django_admin_analytics_permission(request):
    """Unfold callback for showing the dedicated analytics navigation item."""

    return has_platform_analytics_permission(request.user)


def django_admin_dashboard_callback(request, context):
    """Inject concise operations data only for authorized Django administrators."""

    if not has_platform_analytics_permission(request.user):
        context["sdix_analytics_authorized"] = False
        return context

    context.update(
        {
            "sdix_analytics_authorized": True,
            "sdix_dashboard_summary": build_dashboard_summary(),
        }
    )
    return context