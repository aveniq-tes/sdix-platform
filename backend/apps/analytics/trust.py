from collections import Counter

from django.db.models import Count, Exists, OuterRef, Subquery, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.evidence.models import (
    Claim,
    ClaimAssessment,
    ClaimEvidenceLink,
    EvidenceItem,
)

from .definitions import (
    ANALYTICS_PURPOSES,
    TRUST_METRIC_ORDER,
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

VERIFIED = ClaimAssessment.Status.VERIFIED
CORROBORATED = ClaimAssessment.Status.CORROBORATED
SUBMITTED = ClaimAssessment.Status.SUBMITTED
ACCEPTED_STATUSES = {VERIFIED, CORROBORATED}


def _period_claims(organization, start_date, end_date):
    start_at, end_at = datetime_bounds(start_date, end_date)
    return Claim.objects.filter(
        organization_id=organization.pk,
        created_at__gte=start_at,
        created_at__lt=end_at,
    )


def _period_evidence(organization, start_date, end_date):
    start_at, end_at = datetime_bounds(start_date, end_date)
    return EvidenceItem.objects.filter(
        organization_id=organization.pk,
        created_at__gte=start_at,
        created_at__lt=end_at,
    )


def _period_assessments(organization, start_date, end_date):
    start_at, end_at = datetime_bounds(start_date, end_date)
    return ClaimAssessment.objects.filter(
        claim__organization_id=organization.pk,
        created_at__gte=start_at,
        created_at__lt=end_at,
    )


def _annotated_claims(period_claims):
    latest_status = (
        ClaimAssessment.objects.filter(claim_id=OuterRef("pk"))
        .order_by("-created_at", "-id")
        .values("status")[:1]
    )
    return period_claims.annotate(
        current_status=Coalesce(
            Subquery(latest_status), Value(SUBMITTED.value)
        ),
        has_support=Exists(
            ClaimEvidenceLink.objects.filter(
                claim_id=OuterRef("pk"),
                relation=ClaimEvidenceLink.Relation.SUPPORTS,
            )
        ),
        has_contradiction=Exists(
            ClaimEvidenceLink.objects.filter(
                claim_id=OuterRef("pk"),
                relation=ClaimEvidenceLink.Relation.CONTRADICTS,
            )
        ),
        has_context=Exists(
            ClaimEvidenceLink.objects.filter(
                claim_id=OuterRef("pk"),
                relation=ClaimEvidenceLink.Relation.CONTEXT,
            )
        ),
    )


def _status_breakdown(status_counts):
    return decorate_breakdown(
        [
            {
                "key": status,
                "label": label,
                "total": status_counts.get(status, 0),
            }
            for status, label in ClaimAssessment.Status.choices
        ],
        chart="donut",
    )


def _choice_breakdown(counts, choices):
    return decorate_breakdown(
        [
            {
                "key": key,
                "label": label,
                "total": counts.get(key, 0),
            }
            for key, label in choices
        ],
        chart="donut",
    )


def build_trust_analytics(
    *, organization, purpose, start_date, end_date, granularity
):
    """Return a bounded, organization-scoped trust/evidence report.

    The report reads recorded claims, evidence links and append-only
    assessments. It never infers a trust score, and unverified declarations
    stay explicitly labelled as unverified.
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
        namespace="trust",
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
    period_claims = _period_claims(organization, start_date, end_date)
    period_evidence = _period_evidence(organization, start_date, end_date)
    period_assessments = _period_assessments(
        organization, start_date, end_date
    )
    annotated_claims = _annotated_claims(period_claims)

    status_counts = Counter()
    coverage = {
        "with_support": 0,
        "without_support": 0,
        "with_contradiction": 0,
        "with_context": 0,
        "context_only": 0,
        "without_any": 0,
        "accepted_without_support": 0,
        "verified_with_contradiction": 0,
        "corroborated_with_contradiction": 0,
    }
    combination_rows = (
        annotated_claims.values(
            "current_status",
            "has_support",
            "has_contradiction",
            "has_context",
        )
        .annotate(total=Count("pk"))
        .order_by()
    )
    for row in combination_rows:
        total = row["total"]
        status = row["current_status"]
        has_support = bool(row["has_support"])
        has_contradiction = bool(row["has_contradiction"])
        has_context = bool(row["has_context"])

        status_counts[status] += total
        if has_support:
            coverage["with_support"] += total
        else:
            coverage["without_support"] += total
        if has_contradiction:
            coverage["with_contradiction"] += total
        if has_context:
            coverage["with_context"] += total
        if has_context and not has_support and not has_contradiction:
            coverage["context_only"] += total
        if not (has_support or has_contradiction or has_context):
            coverage["without_any"] += total
        if status in ACCEPTED_STATUSES and not has_support:
            coverage["accepted_without_support"] += total
        if status == VERIFIED and has_contradiction:
            coverage["verified_with_contradiction"] += total
        if status == CORROBORATED and has_contradiction:
            coverage["corroborated_with_contradiction"] += total

    category_entries = {
        key: {
            "key": key,
            "label": label,
            "claims": 0,
            "with_support": 0,
            "without_support": 0,
            "with_contradiction": 0,
            "verified": 0,
            "corroborated": 0,
            "unverified": 0,
            "disputed": 0,
            "rejected": 0,
        }
        for key, label in Claim.Category.choices
    }
    category_rows = (
        annotated_claims.values(
            "category",
            "current_status",
            "has_support",
            "has_contradiction",
        )
        .annotate(total=Count("pk"))
        .order_by()
    )
    for row in category_rows:
        entry = category_entries.setdefault(
            row["category"],
            {
                "key": row["category"],
                "label": row["category"],
                "claims": 0,
                "with_support": 0,
                "without_support": 0,
                "with_contradiction": 0,
                "verified": 0,
                "corroborated": 0,
                "unverified": 0,
                "disputed": 0,
                "rejected": 0,
            },
        )
        total = row["total"]
        status = row["current_status"]
        entry["claims"] += total
        if row["has_support"]:
            entry["with_support"] += total
        else:
            entry["without_support"] += total
        if row["has_contradiction"]:
            entry["with_contradiction"] += total
        if status == VERIFIED:
            entry["verified"] += total
        elif status == CORROBORATED:
            entry["corroborated"] += total
        elif status == ClaimAssessment.Status.DISPUTED:
            entry["disputed"] += total
        elif status == ClaimAssessment.Status.REJECTED:
            entry["rejected"] += total
        elif status == SUBMITTED:
            entry["unverified"] += total
    claim_categories = list(category_entries.values())

    evidence_kind_counts = {
        row["kind"]: row["total"]
        for row in period_evidence.values("kind").annotate(total=Count("pk"))
    }
    assessment_method_counts = {
        row["method"]: row["total"]
        for row in period_assessments.values("method").annotate(
            total=Count("pk")
        )
    }
    assessment_status_counts = {
        row["status"]: row["total"]
        for row in period_assessments.values("status").annotate(
            total=Count("pk")
        )
    }

    claims_received = sum(status_counts.values())
    evidence_count = sum(evidence_kind_counts.values())
    assessment_count = sum(assessment_status_counts.values())
    missing_checksum = period_evidence.filter(checksum_sha256="").count()

    summary = {
        "claims_received": claims_received,
        "claims_verified": status_counts.get(VERIFIED, 0),
        "claims_corroborated": status_counts.get(CORROBORATED, 0),
        "claims_unverified": status_counts.get(SUBMITTED, 0),
        "claims_disputed": status_counts.get(
            ClaimAssessment.Status.DISPUTED, 0
        ),
        "claims_rejected": status_counts.get(
            ClaimAssessment.Status.REJECTED, 0
        ),
        "claims_expired": status_counts.get(
            ClaimAssessment.Status.EXPIRED, 0
        ),
        "claims_superseded": status_counts.get(
            ClaimAssessment.Status.SUPERSEDED, 0
        ),
        "claims_with_supporting_evidence": coverage["with_support"],
        "claims_with_contradicting_evidence": coverage["with_contradiction"],
        "claims_accepted_without_support": coverage[
            "accepted_without_support"
        ],
        "claims_without_any_evidence": coverage["without_any"],
        "evidence_items_received": evidence_count,
        "claim_assessments_recorded": assessment_count,
    }
    coverage_payload = {
        "claims_with_supporting_evidence": coverage["with_support"],
        "claims_without_supporting_evidence": coverage["without_support"],
        "claims_with_contradicting_evidence": coverage["with_contradiction"],
        "claims_accepted_without_support": coverage[
            "accepted_without_support"
        ],
        "claims_with_context_only": coverage["context_only"],
        "claims_without_any_evidence": coverage["without_any"],
        "verified_claims_with_contradiction": coverage[
            "verified_with_contradiction"
        ],
        "corroborated_claims_with_contradiction": coverage[
            "corroborated_with_contradiction"
        ],
    }
    data_quality = {
        "evidence_items_missing_checksum": missing_checksum,
    }

    claims_by_bucket = _bucket_counts(period_claims, granularity)
    assessments_by_bucket = _bucket_counts(period_assessments, granularity)
    evidence_by_bucket = _bucket_counts(period_evidence, granularity)

    daily = []
    for bucket in report_buckets(start_date, end_date, granularity):
        daily.append(
            {
                "date": bucket.isoformat(),
                "label": bucket_label(bucket, granularity),
                "claims_received": claims_by_bucket.get(bucket, 0),
                "claim_assessments": assessments_by_bucket.get(bucket, 0),
                "evidence_items_received": evidence_by_bucket.get(bucket, 0),
            }
        )

    chart_series = [
        _chart_series(
            "claims_received",
            "Claims received",
            "analytics-line-blue",
            [row["claims_received"] for row in daily],
            daily,
        ),
        _chart_series(
            "evidence_items_received",
            "Evidence items received",
            "analytics-line-green",
            [row["evidence_items_received"] for row in daily],
            daily,
        ),
    ]

    partial_notes = []
    if missing_checksum:
        partial_notes.append(
            f"{missing_checksum} evidence item(s) in the period have no "
            "recorded checksum."
        )

    review_signals = []
    if coverage["accepted_without_support"]:
        review_signals.append(
            f"{coverage['accepted_without_support']} claim(s) with an accepted "
            "status have no recorded supporting evidence link."
        )
    if coverage["verified_with_contradiction"]:
        review_signals.append(
            f"{coverage['verified_with_contradiction']} verified claim(s) also "
            "have recorded contradicting evidence."
        )
    if coverage["corroborated_with_contradiction"]:
        review_signals.append(
            f"{coverage['corroborated_with_contradiction']} corroborated "
            "claim(s) also have recorded contradicting evidence."
        )

    is_empty = not (claims_received or evidence_count or assessment_count)
    empty_message = (
        "No claims, evidence items or claim assessments were recorded for "
        "this organization in the selected period."
        if is_empty
        else ""
    )

    metric_period = _response_period(
        organization, start_date, end_date, granularity
    )
    metrics = enrich_metric_definitions(
        TRUST_METRIC_ORDER,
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
        "coverage": coverage_payload,
        "data_quality": data_quality,
        "partial": {"is_partial": bool(partial_notes), "notes": partial_notes},
        "review_signals": review_signals,
        "empty_state": {"is_empty": is_empty, "message": empty_message},
        "daily": daily,
        "chart_series": chart_series,
        "breakdowns": {
            "claim_statuses": _status_breakdown(status_counts),
            "claim_categories": decorate_breakdown(
                [
                    {
                        "key": entry["key"],
                        "label": entry["label"],
                        "total": entry["claims"],
                    }
                    for entry in claim_categories
                ],
                chart="donut",
            ),
            "evidence_coverage": decorate_breakdown(
                [
                    {
                        "key": "with_support",
                        "label": "With supporting evidence",
                        "total": coverage["with_support"],
                    },
                    {
                        "key": "without_support",
                        "label": "Without supporting evidence",
                        "total": coverage["without_support"],
                    },
                ],
                chart="donut",
            ),
            "evidence_kinds": _choice_breakdown(
                evidence_kind_counts, EvidenceItem.Kind.choices
            ),
            "assessment_methods": _choice_breakdown(
                assessment_method_counts, ClaimAssessment.Method.choices
            ),
            "assessment_statuses": _choice_breakdown(
                assessment_status_counts, ClaimAssessment.Status.choices
            ),
        },
        "claim_category_coverage": claim_categories,
        "metrics": metrics,
        "limitations": [
            "Claim status is the latest append-only assessment status. "
            "Status transitions are not individually timestamped, so trend "
            "counts are creation events, not transitions.",
            "Trust and evidence metrics are derived from recorded claims, "
            "evidence links and assessments only. No trust score is inferred.",
            "Claims with status 'submitted' are declarations, not verified "
            "facts, and remain explicitly labelled unverified.",
            "Contradicting evidence is a recorded signal for review, not a "
            "final conclusion.",
            "Accepted claims without supporting evidence and accepted claims "
            "with contradicting evidence are reported as review signals; the "
            "report itself remains complete.",
            "Claims and evidence are organization-scoped and are not filtered "
            "by the declared analytics purpose; the purpose is a governance "
            "declaration only.",
            "This report does not expose claim text, evidence titles, source "
            "URIs, evidence checksums or user identifiers.",
            "Evidence items are immutable; missing checksums are reported, not "
            "repaired.",
        ],
    }
