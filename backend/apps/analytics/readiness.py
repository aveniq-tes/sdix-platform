import hashlib
import json
from collections import Counter

from django.db.models import Count, F, OuterRef, Subquery
from django.utils import timezone

from apps.readiness.models import ReadinessAssessment

from .definitions import (
    ANALYTICS_PURPOSES,
    READINESS_METRIC_ORDER,
    enrich_metric_definitions,
)
from .filters import bucket_label, datetime_bounds, report_buckets
from .presentation import decorate_breakdown
from .services import (
    _bucket_counts,
    _chart_series,
    _response_period,
    cached_report,
)

MAX_LATEST_ASSESSMENTS = 100
MAX_REASON_BREAKDOWNS = 25
MAX_REASON_LIST = 50


def _period_queryset(organization, purpose, start_date, end_date):
    start_at, end_at = datetime_bounds(start_date, end_date)
    return ReadinessAssessment.objects.filter(
        organization_id=organization.pk,
        purpose=purpose,
        created_at__gte=start_at,
        created_at__lt=end_at,
    )


def _latest_per_version(period_queryset):
    """Latest stored assessment per dataset version within the period."""

    latest_id = (
        period_queryset.filter(dataset_version_id=OuterRef("dataset_version_id"))
        .order_by("-created_at", "-id")
        .values("pk")[:1]
    )
    return period_queryset.annotate(
        latest_id=Subquery(latest_id)
    ).filter(pk=F("latest_id"))


def _checksum(snapshot):
    return hashlib.sha256(
        json.dumps(
            snapshot,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            default=str,
        ).encode("utf-8")
    ).hexdigest()


def _string_codes(value):
    if not isinstance(value, (list, tuple)):
        return []
    codes = []
    for item in value:
        if isinstance(item, str) and item.strip():
            codes.append(item.strip())
    return codes


def _reason_label(code):
    text = str(code).replace("_", " ").strip()
    return text[:1].upper() + text[1:] if text else "Unknown reason"


def _reason_breakdown(counter):
    rows = counter.most_common(MAX_REASON_BREAKDOWNS)
    entries = [
        {"key": key, "label": _reason_label(key), "total": total}
        for key, total in rows
    ]
    remaining = sum(counter.values()) - sum(total for _, total in rows)
    if remaining:
        entries.append(
            {"key": "other", "label": "Other reasons", "total": remaining}
        )
    return decorate_breakdown(entries, chart="donut")


def _outcome_label(outcome):
    return dict(ReadinessAssessment.Outcome.choices).get(outcome, outcome)


def build_readiness_analytics(
    *, organization, purpose, start_date, end_date, granularity
):
    """Return a bounded, organization-scoped readiness drill-down report.

    The report reads immutable stored ``ReadinessAssessment`` outcomes and
    snapshots. It never re-runs readiness rules and never treats an outcome as
    an authorization grant.
    """

    if purpose not in ANALYTICS_PURPOSES:
        raise ValueError("Unknown analytics purpose.")

    material = "|".join(
        (
            str(organization.pk),
            purpose,
            start_date.isoformat(),
            end_date.isoformat(),
            granularity,
        )
    )
    return cached_report(
        namespace="readiness",
        material=material,
        build=lambda cache_seconds: _build_report(
            organization=organization,
            purpose=purpose,
            start_date=start_date,
            end_date=end_date,
            granularity=granularity,
            cache_seconds=cache_seconds,
        ),
    )


def _build_report(
    *,
    organization,
    purpose,
    start_date,
    end_date,
    granularity,
    cache_seconds,
):
    generated_at = timezone.now().isoformat()
    period = _period_queryset(organization, purpose, start_date, end_date)

    outcome_counts = {
        row["outcome"]: row["total"]
        for row in period.values("outcome")
        .annotate(total=Count("pk"))
        .order_by("outcome")
    }
    total_assessments = sum(outcome_counts.values())
    version_count = (
        period.values("dataset_version_id").distinct().count()
    )

    latest_queryset = _latest_per_version(period).order_by("-created_at", "-id")
    latest_total = latest_queryset.count()
    latest_rows = list(
        latest_queryset.values(
            "pk",
            "outcome",
            "action",
            "engine_version",
            "profile_version",
            "checksum_sha256",
            "created_at",
            "snapshot",
            "dataset_version__version_number",
        )[:MAX_LATEST_ASSESSMENTS]
    )

    blockers = Counter()
    missing_evidence = Counter()
    review_reasons = Counter()
    conditions = Counter()
    latest_assessments = []
    integrity_gaps = 0
    incomplete_engine_metadata = 0

    for row in latest_rows:
        snapshot = row["snapshot"] if isinstance(row["snapshot"], dict) else {}
        checks = snapshot.get("checks")
        checks = checks if isinstance(checks, list) else []
        row_blockers = _string_codes(snapshot.get("blockers"))
        row_missing = _string_codes(snapshot.get("missing_evidence"))
        row_reviews = _string_codes(snapshot.get("human_review_reasons"))
        row_conditions = _string_codes(snapshot.get("conditions"))

        blockers.update(row_blockers)
        missing_evidence.update(row_missing)
        review_reasons.update(row_reviews)
        conditions.update(row_conditions)

        checks_total = len(checks)
        checks_passed = sum(
            1
            for check in checks
            if isinstance(check, dict) and bool(check.get("passed"))
        )

        stored_checksum = row["checksum_sha256"] or ""
        actual_checksum = _checksum(snapshot)
        integrity_ok = bool(stored_checksum) and (
            stored_checksum == actual_checksum
        )
        if not integrity_ok:
            integrity_gaps += 1
        if not row["engine_version"] or not row["profile_version"]:
            incomplete_engine_metadata += 1

        latest_assessments.append(
            {
                "assessment_id": str(row["pk"]),
                "dataset_version_number": row[
                    "dataset_version__version_number"
                ],
                "outcome": row["outcome"],
                "outcome_label": _outcome_label(row["outcome"]),
                "action": row["action"],
                "engine_version": row["engine_version"],
                "profile_version": row["profile_version"],
                "snapshot_sha256": stored_checksum,
                "snapshot_integrity_ok": integrity_ok,
                "created_at": row["created_at"].isoformat(),
                "counts": {
                    "checks_total": checks_total,
                    "checks_passed": checks_passed,
                    "checks_failed": checks_total - checks_passed,
                    "blockers": len(row_blockers),
                    "missing_evidence": len(row_missing),
                    "human_review_reasons": len(row_reviews),
                    "conditions": len(row_conditions),
                },
                "blockers": sorted(row_blockers)[:MAX_REASON_LIST],
                "missing_evidence": sorted(row_missing)[:MAX_REASON_LIST],
                "human_review_reasons": sorted(row_reviews)[
                    :MAX_REASON_LIST
                ],
                "conditions": sorted(row_conditions)[:MAX_REASON_LIST],
            }
        )

    outcome_breakdown = decorate_breakdown(
        [
            {
                "key": outcome,
                "label": label,
                "total": outcome_counts.get(outcome, 0),
            }
            for outcome, label in ReadinessAssessment.Outcome.choices
        ],
        chart="donut",
    )

    blocked_by_bucket = _bucket_counts(
        period.filter(outcome=ReadinessAssessment.Outcome.BLOCKED),
        granularity,
    )
    review_by_bucket = _bucket_counts(
        period.filter(outcome=ReadinessAssessment.Outcome.REVIEW),
        granularity,
    )
    insufficient_by_bucket = _bucket_counts(
        period.filter(outcome=ReadinessAssessment.Outcome.INSUFFICIENT),
        granularity,
    )
    assessments_by_bucket = _bucket_counts(period, granularity)

    daily = []
    for bucket in report_buckets(start_date, end_date, granularity):
        daily.append(
            {
                "date": bucket.isoformat(),
                "label": bucket_label(bucket, granularity),
                "readiness_assessments": assessments_by_bucket.get(bucket, 0),
                "readiness_blocked": blocked_by_bucket.get(bucket, 0),
                "readiness_requires_review": review_by_bucket.get(bucket, 0),
                "readiness_insufficient_evidence": insufficient_by_bucket.get(
                    bucket, 0
                ),
            }
        )

    chart_series = [
        _chart_series(
            "readiness_assessments",
            "Readiness assessments",
            "analytics-line-blue",
            [row["readiness_assessments"] for row in daily],
            daily,
        ),
        _chart_series(
            "readiness_blocked",
            "Blocked assessments",
            "analytics-line-red",
            [row["readiness_blocked"] for row in daily],
            daily,
        ),
    ]

    missing_checksum = period.filter(checksum_sha256="").count()

    summary = {
        "readiness_assessments": total_assessments,
        "readiness_versions": version_count,
        "readiness_latest_assessments": len(latest_assessments),
        "readiness_eligible_assessments": outcome_counts.get(
            ReadinessAssessment.Outcome.ELIGIBLE, 0
        ),
        "readiness_conditional_assessments": outcome_counts.get(
            ReadinessAssessment.Outcome.CONDITIONAL, 0
        ),
        "readiness_review_assessments": outcome_counts.get(
            ReadinessAssessment.Outcome.REVIEW, 0
        ),
        "readiness_blocked_assessments": outcome_counts.get(
            ReadinessAssessment.Outcome.BLOCKED, 0
        ),
        "readiness_insufficient_assessments": outcome_counts.get(
            ReadinessAssessment.Outcome.INSUFFICIENT, 0
        ),
        "readiness_blocker_occurrences": sum(blockers.values()),
        "readiness_missing_evidence_occurrences": sum(
            missing_evidence.values()
        ),
        "readiness_review_reason_occurrences": sum(
            review_reasons.values()
        ),
        "readiness_snapshot_integrity_gaps": integrity_gaps,
        "readiness_incomplete_engine_metadata": incomplete_engine_metadata,
        "readiness_assessments_missing_checksum": missing_checksum,
    }
    data_quality = {
        "readiness_snapshot_integrity_gaps": integrity_gaps,
        "readiness_incomplete_engine_metadata": incomplete_engine_metadata,
        "readiness_assessments_missing_checksum": missing_checksum,
    }

    partial_notes = []
    if latest_total > MAX_LATEST_ASSESSMENTS:
        partial_notes.append(
            f"The drill-down shows the latest assessment for "
            f"{MAX_LATEST_ASSESSMENTS} dataset versions; "
            f"{latest_total - MAX_LATEST_ASSESSMENTS} additional version(s) "
            "with assessments in this period are not shown."
        )
    if integrity_gaps:
        partial_notes.append(
            f"{integrity_gaps} latest assessment snapshot(s) failed stored "
            "checksum verification."
        )
    if incomplete_engine_metadata:
        partial_notes.append(
            f"{incomplete_engine_metadata} latest assessment(s) have "
            "incomplete engine or profile metadata."
        )
    if missing_checksum:
        partial_notes.append(
            f"{missing_checksum} stored assessment(s) in the period have no "
            "snapshot checksum."
        )

    is_empty = total_assessments == 0
    empty_message = (
        "No stored readiness assessments were recorded for this purpose in "
        "the selected period."
        if is_empty
        else ""
    )

    metric_period = _response_period(
        organization, start_date, end_date, granularity
    )
    metrics = enrich_metric_definitions(
        READINESS_METRIC_ORDER,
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
        "reporting_period": {
            "start": start_date.isoformat(),
            "end": end_date.isoformat(),
            "granularity": granularity,
        },
        "freshness": {
            "generated_at": generated_at,
            "data_as_of": generated_at,
            "source": "live_postgresql_aggregation",
            "cache_hit": False,
            "cache_seconds": cache_seconds,
        },
        "summary": summary,
        "data_quality": data_quality,
        "partial": {"is_partial": bool(partial_notes), "notes": partial_notes},
        "empty_state": {"is_empty": is_empty, "message": empty_message},
        "daily": daily,
        "chart_series": chart_series,
        "breakdowns": {
            "outcomes": outcome_breakdown,
            "blockers": _reason_breakdown(blockers),
            "missing_evidence": _reason_breakdown(missing_evidence),
            "human_review_reasons": _reason_breakdown(review_reasons),
            "conditions": _reason_breakdown(conditions),
        },
        "latest_assessments": latest_assessments,
        "latest_assessments_truncated": latest_total > MAX_LATEST_ASSESSMENTS,
        "metrics": metrics,
        "limitations": [
            "Readiness outcomes and snapshot reasons are read from immutable "
            "stored assessments; analytics does not re-run readiness rules.",
            "The drill-down lists the latest assessment per dataset version "
            "within the selected period and is bounded; truncation is "
            "reported explicitly.",
            "Blocker, missing-evidence and human-review frequencies are counts "
            "of stored rule codes. They are not a readiness score.",
            "A stored assessment does not grant access; policy must be "
            "re-checked at execution time.",
            "Snapshots may reference evidence that has changed since the "
            "assessment was recorded; analytics does not re-validate those "
            "claims.",
            "This report exposes aggregate codes and assessment record "
            "identifiers only. It does not expose claim text, evidence "
            "content, artifact storage keys or user identifiers.",
        ],
    }
