import hashlib
from datetime import datetime

from django.conf import settings
from django.core.cache import cache
from django.db.models import Count, Q, Sum
from django.db.models.functions import TruncDate, TruncMonth, TruncWeek
from django.utils import timezone

from apps.inspection.models import InspectionRun
from apps.intake.models import Artifact
from apps.readiness.models import ReadinessAssessment

from .definitions import (
    ALL_METRIC_ORDER,
    ANALYTICS_PURPOSES,
    enrich_metric_definitions,
)
from .filters import bucket_label, datetime_bounds, report_buckets
from .presentation import area_points, decorate_breakdown, line_points

ARTIFACT_ORG_FILTER = "dataset_version__dataset__organization_id"
MAX_FORMAT_BREAKDOWNS = 12


def _artifact_queryset(organization):
    return Artifact.objects.filter(
        **{ARTIFACT_ORG_FILTER: organization.pk}
    )


def _period_artifact_queryset(organization, start_date, end_date):
    start_at, end_at = datetime_bounds(start_date, end_date)
    return _artifact_queryset(organization).filter(
        created_at__gte=start_at,
        created_at__lt=end_at,
    )


def _period_inspection_queryset(organization, start_date, end_date):
    start_at, end_at = datetime_bounds(start_date, end_date)
    return InspectionRun.objects.filter(
        organization_id=organization.pk,
        created_at__gte=start_at,
        created_at__lt=end_at,
    )


def _truncation(granularity):
    return {
        "day": TruncDate,
        "week": TruncWeek,
        "month": TruncMonth,
    }[granularity]


def _normalize_bucket(value):
    return value.date() if isinstance(value, datetime) else value


def _bucket_counts(queryset, granularity):
    rows = (
        queryset.annotate(bucket=_truncation(granularity)("created_at"))
        .values("bucket")
        .annotate(total=Count("pk"))
        .order_by("bucket")
    )
    return {_normalize_bucket(row["bucket"]): row["total"] for row in rows}


def _bucket_sums(queryset, field, granularity):
    rows = (
        queryset.annotate(bucket=_truncation(granularity)("created_at"))
        .values("bucket")
        .annotate(total=Sum(field))
        .order_by("bucket")
    )
    return {
        _normalize_bucket(row["bucket"]): row["total"] or 0 for row in rows
    }


def _state_breakdown(queryset, choices):
    counts = {
        row["state"]: row["total"]
        for row in queryset.values("state").annotate(total=Count("pk"))
    }
    return decorate_breakdown(
        [
            {"key": key, "label": label, "total": counts.get(key, 0)}
            for key, label in choices
        ],
        chart="donut",
    )


def _format_breakdown(queryset):
    rows = list(
        queryset.values("detected_format")
        .annotate(total=Count("pk"))
        .order_by("-total", "detected_format")
    )
    entries = [
        {
            "key": row["detected_format"] or "unknown",
            "label": (row["detected_format"] or "Unknown").upper(),
            "total": row["total"],
        }
        for row in rows[:MAX_FORMAT_BREAKDOWNS]
    ]
    if len(rows) > MAX_FORMAT_BREAKDOWNS:
        entries.append(
            {
                "key": "other",
                "label": "Other formats",
                "total": sum(
                    row["total"] for row in rows[MAX_FORMAT_BREAKDOWNS:]
                ),
            }
        )
    return decorate_breakdown(entries, chart="donut")


def _chart_series(key, title, color_class, values, daily):
    max_value = max(values) or 1
    last_index = max(len(values) - 1, 1)
    points = []
    for index, row in enumerate(daily):
        row[f"{key}_x"] = round(index * 1000 / last_index)
        row[f"{key}_y"] = 100 - round(row[key] * 90 / max_value)
        points.append(
            {
                "label": row["label"],
                "date": row["date"],
                "value": row[key],
                "x": row[f"{key}_x"],
                "y": row[f"{key}_y"],
            }
        )
    return {
        "key": key,
        "title": title,
        "color_class": color_class,
        "points": line_points(values),
        "area_points": area_points(values),
        "total": sum(values),
        "values": points,
    }


def _cache_seconds():
    raw = getattr(settings, "SDIX_ANALYTICS_CACHE_SECONDS", 0)
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return 0
    return min(max(value, 0), 3600)


def _cache_key(*, organization, purpose, start_date, end_date, granularity):
    material = "|".join(
        (
            str(organization.pk),
            purpose,
            start_date.isoformat(),
            end_date.isoformat(),
            granularity,
        )
    )
    digest = hashlib.sha256(material.encode("utf-8")).hexdigest()
    return f"sdix-analytics-intake-v1:{digest}"


def _generic_cache_key(namespace, material):
    digest = hashlib.sha256(material.encode("utf-8")).hexdigest()
    return f"sdix-analytics-{namespace}-v1:{digest}"


def cached_report(*, namespace, material, build):
    """Cache an aggregate report body when the bounded cache is enabled.

    ``build`` receives the effective cache window so it can embed truthful
    freshness metadata. Only the aggregate body is cached; authorization is
    always re-evaluated at the API boundary.
    """

    cache_seconds = _cache_seconds()
    cache_key = _generic_cache_key(namespace, material)
    if cache_seconds:
        try:
            cached = cache.get(cache_key)
        except Exception:
            cached = None
        if cached is not None:
            cached = dict(cached)
            cached["freshness"] = dict(cached["freshness"])
            cached["freshness"]["cache_hit"] = True
            cached["freshness"]["cache_seconds"] = cache_seconds
            return cached

    report = build(cache_seconds)
    if cache_seconds:
        try:
            cache.set(cache_key, report, timeout=cache_seconds)
        except Exception:
            pass
    return report


def _response_period(organization, start_date, end_date, granularity):
    return {
        "start": start_date.isoformat(),
        "end": end_date.isoformat(),
        "granularity": granularity,
        "organization_id": str(organization.pk),
    }


def build_intake_analytics(
    *,
    organization,
    purpose,
    start_date,
    end_date,
    granularity,
):
    """Return a bounded, organization-scoped intake analytics report.

    The report is built from authoritative intake and inspection records. A
    short cache is optional and disabled by default; when enabled, the response
    states that it is a cache hit and still includes the generation timestamp.
    """

    if purpose not in ANALYTICS_PURPOSES:
        raise ValueError("Unknown analytics purpose.")

    cache_seconds = _cache_seconds()
    cache_key = _cache_key(
        organization=organization,
        purpose=purpose,
        start_date=start_date,
        end_date=end_date,
        granularity=granularity,
    )
    if cache_seconds:
        try:
            cached = cache.get(cache_key)
        except Exception:
            cached = None
        if cached is not None:
            cached = dict(cached)
            cached["freshness"] = dict(cached["freshness"])
            cached["freshness"]["cache_hit"] = True
            cached["freshness"]["cache_seconds"] = cache_seconds
            return cached

    report = _build_intake_analytics_report(
        organization=organization,
        purpose=purpose,
        start_date=start_date,
        end_date=end_date,
        granularity=granularity,
        cache_seconds=cache_seconds,
    )
    if cache_seconds:
        try:
            cache.set(cache_key, report, timeout=cache_seconds)
        except Exception:
            pass
    return report


def _build_intake_analytics_report(
    *,
    organization,
    purpose,
    start_date,
    end_date,
    granularity,
    cache_seconds,
):
    generated_at = timezone.now().isoformat()
    artifacts = _period_artifact_queryset(organization, start_date, end_date)
    inspections = _period_inspection_queryset(
        organization, start_date, end_date
    )
    start_at, end_at = datetime_bounds(start_date, end_date)
    readiness_assessments = ReadinessAssessment.objects.filter(
        organization_id=organization.pk,
        purpose=purpose,
        created_at__gte=start_at,
        created_at__lt=end_at,
    )

    artifact_totals = artifacts.aggregate(
        artifacts_received=Count("pk"),
        artifact_bytes_received=Sum("byte_size"),
        artifacts_scanner_cleared=Count(
            "pk", filter=Q(state=Artifact.State.CLEAN)
        ),
        artifacts_approved=Count(
            "pk", filter=Q(state=Artifact.State.APPROVED)
        ),
        artifacts_failed=Count(
            "pk", filter=Q(state=Artifact.State.FAILED)
        ),
        artifacts_rejected=Count(
            "pk", filter=Q(state=Artifact.State.REJECTED)
        ),
        artifacts_without_scanner_metadata=Count(
            "pk",
            filter=Q(
                state__in=(Artifact.State.CLEAN, Artifact.State.APPROVED)
            )
            & (Q(scanner_name="") | Q(scanner_version="")),
        ),
    )
    artifact_totals["artifact_bytes_received"] = (
        artifact_totals["artifact_bytes_received"] or 0
    )

    inspection_totals = inspections.aggregate(
        inspection_runs=Count("pk"),
        inspection_failures=Count(
            "pk", filter=Q(state=InspectionRun.State.FAILED)
        ),
        completed_inspections_without_timing=Count(
            "pk",
            filter=Q(state=InspectionRun.State.COMPLETED)
            & (
                Q(started_at__isnull=True)
                | Q(finished_at__isnull=True)
            ),
        ),
    )
    readiness_outcome_counts = {
        row["outcome"]: row["total"]
        for row in readiness_assessments.values("outcome")
        .annotate(total=Count("pk"))
        .order_by("outcome")
    }
    readiness_breakdown = decorate_breakdown(
        [
            {
                "key": outcome,
                "label": label,
                "total": readiness_outcome_counts.get(outcome, 0),
            }
            for outcome, label in ReadinessAssessment.Outcome.choices
        ],
        chart="donut",
    )
    readiness_assessment_count = sum(readiness_outcome_counts.values())

    attention_totals = _artifact_queryset(organization).aggregate(
        pending_scan=Count(
            "pk",
            filter=Q(
                state__in=(
                    Artifact.State.UPLOADING,
                    Artifact.State.QUARANTINED,
                    Artifact.State.SCANNING,
                )
            ),
        ),
        awaiting_approval=Count(
            "pk", filter=Q(state=Artifact.State.CLEAN)
        ),
        failed_now=Count(
            "pk", filter=Q(state=Artifact.State.FAILED)
        ),
    )

    summary = {
        metric_id: artifact_totals.get(metric_id, 0)
        for metric_id in (
            "artifacts_received",
            "artifact_bytes_received",
            "artifacts_scanner_cleared",
            "artifacts_approved",
            "artifacts_failed",
            "artifacts_rejected",
        )
    }
    summary.update(
        {
            "inspection_runs": inspection_totals["inspection_runs"],
            "inspection_failures": inspection_totals["inspection_failures"],
            "readiness_assessments": readiness_assessment_count,
        }
    )
    attention = {
        key: attention_totals.get(key, 0)
        for key in ("pending_scan", "awaiting_approval", "failed_now")
    }
    data_quality = {
        "artifacts_without_scanner_metadata": artifact_totals[
            "artifacts_without_scanner_metadata"
        ],
        "completed_inspections_without_timing": inspection_totals[
            "completed_inspections_without_timing"
        ],
    }

    failed_by_bucket = _bucket_counts(
        artifacts.filter(state=Artifact.State.FAILED), granularity
    )
    rejected_by_bucket = _bucket_counts(
        artifacts.filter(state=Artifact.State.REJECTED), granularity
    )
    inventory_by_bucket = _bucket_counts(artifacts, granularity)
    bytes_by_bucket = _bucket_sums(artifacts, "byte_size", granularity)
    inspections_by_bucket = _bucket_counts(inspections, granularity)
    inspection_failures_by_bucket = _bucket_counts(
        inspections.filter(state=InspectionRun.State.FAILED), granularity
    )
    readiness_by_bucket = _bucket_counts(readiness_assessments, granularity)

    daily = []
    for bucket in report_buckets(start_date, end_date, granularity):
        daily.append(
            {
                "date": bucket.isoformat(),
                "label": bucket_label(bucket, granularity),
                "artifacts_received": inventory_by_bucket.get(bucket, 0),
                "artifact_bytes_received": bytes_by_bucket.get(bucket, 0),
                "artifacts_failed": failed_by_bucket.get(bucket, 0),
                "artifacts_rejected": rejected_by_bucket.get(bucket, 0),
                "inspection_runs": inspections_by_bucket.get(bucket, 0),
                "inspection_failures": inspection_failures_by_bucket.get(
                    bucket, 0
                ),
                "readiness_assessments": readiness_by_bucket.get(bucket, 0),
            }
        )

    received_values = [row["artifacts_received"] for row in daily]
    inspection_values = [row["inspection_runs"] for row in daily]
    chart_series = [
        _chart_series(
            "artifacts_received",
            "Artifacts received",
            "analytics-line-blue",
            received_values,
            daily,
        ),
        _chart_series(
            "inspection_runs",
            "Inspection runs",
            "analytics-line-green",
            inspection_values,
            daily,
        ),
    ]

    breakdowns = {
        "artifact_states": _state_breakdown(
            artifacts, Artifact.State.choices
        ),
        "artifact_formats": _format_breakdown(artifacts),
        "inspection_states": _state_breakdown(
            inspections, InspectionRun.State.choices
        ),
        "readiness_outcomes": readiness_breakdown,
    }

    partial_notes = []
    if data_quality["artifacts_without_scanner_metadata"]:
        partial_notes.append(
            f"{data_quality['artifacts_without_scanner_metadata']} "
            "scanner-cleared or approved receipt(s) have incomplete scanner "
            "metadata."
        )
    if data_quality["completed_inspections_without_timing"]:
        partial_notes.append(
            f"{data_quality['completed_inspections_without_timing']} "
            "completed inspection run(s) have incomplete timing data."
        )

    has_period_activity = bool(
        summary["artifacts_received"]
        or summary["inspection_runs"]
        or summary["readiness_assessments"]
    )
    has_current_attention = bool(
        attention["pending_scan"]
        or attention["awaiting_approval"]
        or attention["failed_now"]
    )
    is_empty = not has_period_activity and not has_current_attention
    empty_message = (
        "No intake activity or current intake backlog was recorded for this "
        "organization."
        if is_empty
        else ""
    )

    reporting_period = {
        "start": start_date.isoformat(),
        "end": end_date.isoformat(),
        "granularity": granularity,
    }
    metric_period = _response_period(
        organization, start_date, end_date, granularity
    )
    metrics = enrich_metric_definitions(
        ALL_METRIC_ORDER,
        period=metric_period,
        generated_at=generated_at,
    )

    return {
        "organization": {
            "id": str(organization.pk),
            "name": organization.name,
        },
        "purpose": purpose,
        "purpose_label": ANALYTICS_PURPOSES[purpose],
        "date_from": start_date.isoformat(),
        "date_to": end_date.isoformat(),
        "granularity": granularity,
        "reporting_period": reporting_period,
        "freshness": {
            "generated_at": generated_at,
            "data_as_of": generated_at,
            "source": "live_postgresql_aggregation",
            "cache_hit": False,
            "cache_seconds": cache_seconds,
        },
        "summary": summary,
        "attention": attention,
        "data_quality": data_quality,
        "partial": {
            "is_partial": bool(partial_notes),
            "notes": partial_notes,
        },
        "empty_state": {
            "is_empty": is_empty,
            "message": empty_message,
        },
        "daily": daily,
        "series": {
            "artifacts_received": {
                "total": summary["artifacts_received"]
            },
            "inspection_runs": {"total": summary["inspection_runs"]},
        },
        "chart_series": chart_series,
        "breakdowns": breakdowns,
        "metrics": metrics,
        "limitations": [
            "Artifact state is a current value, not an event history.",
            "Artifact failures and rejections are counted among receipts in the "
            "selected period whose current state is failed or rejected.",
            "Byte totals use recorded artifact metadata, not provider-level "
            "object-storage usage.",
            "Inspection findings are signals, not scientific, legal or "
            "certification conclusions.",
            "This report contains aggregate metadata only; it does not expose "
            "private artifact content or raw records.",
        ],
    }
