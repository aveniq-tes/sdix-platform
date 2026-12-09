"""Metric metadata for organization-scoped analytics.

Every metric exposed by an analytics endpoint must have an entry here. The
entry is part of the API contract: callers can see where a number came from,
how it was calculated, which reporting period it covers and which organization
it is scoped to.
"""

ANALYTICS_PURPOSES = {
    "internal_quality_review": "Internal quality review",
    "governance_review": "Governance review",
    "research_analysis": "Research analysis",
}
DEFAULT_PURPOSE = "internal_quality_review"

GRANULARITIES = ("day", "week", "month")
DEFAULT_GRANULARITY = "day"
DEFAULT_RANGE_DAYS = 30
MAX_RANGE_DAYS = 366
MAX_REPORT_BUCKETS = 400

ARTIFACT_SOURCE = (
    "intake.Artifact, scoped through "
    "dataset_version.dataset.organization_id"
)
INSPECTION_SOURCE = (
    "inspection.InspectionRun.organization_id and "
    "inspection.InspectionRun.created_at"
)
READINESS_SOURCE = (
    "readiness.ReadinessAssessment.organization_id, purpose, "
    "created_at and outcome"
)
CURRENT_SNAPSHOT = "current_snapshot_at_generated_at"
SELECTED_PERIOD = "selected_reporting_period"

METRIC_DEFINITIONS = {
    "artifacts_received": {
        "id": "artifacts_received",
        "label": "Artifacts received",
        "unit": "count",
        "definition": (
            "Number of artifact records whose receipt timestamp falls within "
            "the selected reporting period."
        ),
        "source_of_truth": ARTIFACT_SOURCE,
        "calculation": (
            "COUNT(*) WHERE Artifact.created_at >= period start "
            "AND Artifact.created_at < period end"
        ),
        "reporting_period": SELECTED_PERIOD,
        "organization_scope": "single_organization",
    },
    "artifact_bytes_received": {
        "id": "artifact_bytes_received",
        "label": "Artifact bytes received",
        "unit": "bytes",
        "definition": (
            "Sum of recorded artifact byte sizes for receipts in the selected "
            "reporting period. This is recorded metadata, not provider-level "
            "object-storage usage."
        ),
        "source_of_truth": f"{ARTIFACT_SOURCE}; Artifact.byte_size",
        "calculation": (
            "SUM(Artifact.byte_size) WHERE Artifact.created_at >= period start "
            "AND Artifact.created_at < period end"
        ),
        "reporting_period": SELECTED_PERIOD,
        "organization_scope": "single_organization",
    },
    "artifacts_scanner_cleared": {
        "id": "artifacts_scanner_cleared",
        "label": "Scanner-cleared",
        "unit": "count",
        "definition": (
            "Receipts in the selected period whose current artifact state is "
            "'clean' (scanner cleared, awaiting human approval)."
        ),
        "source_of_truth": f"{ARTIFACT_SOURCE}; Artifact.state",
        "calculation": (
            "COUNT(*) WHERE created_at in period AND current state = 'clean'"
        ),
        "reporting_period": SELECTED_PERIOD,
        "organization_scope": "single_organization",
    },
    "artifacts_approved": {
        "id": "artifacts_approved",
        "label": "Approved",
        "unit": "count",
        "definition": (
            "Receipts in the selected period whose current artifact state is "
            "'approved'."
        ),
        "source_of_truth": f"{ARTIFACT_SOURCE}; Artifact.state",
        "calculation": (
            "COUNT(*) WHERE created_at in period AND current state = 'approved'"
        ),
        "reporting_period": SELECTED_PERIOD,
        "organization_scope": "single_organization",
    },
    "artifacts_failed": {
        "id": "artifacts_failed",
        "label": "Failed",
        "unit": "count",
        "definition": (
            "Receipts in the selected period whose current artifact state is "
            "'failed'. State transitions are not individually timestamped, so "
            "this is not an event-time failure count."
        ),
        "source_of_truth": f"{ARTIFACT_SOURCE}; Artifact.state",
        "calculation": (
            "COUNT(*) WHERE created_at in period AND current state = 'failed'"
        ),
        "reporting_period": SELECTED_PERIOD,
        "organization_scope": "single_organization",
    },
    "artifacts_rejected": {
        "id": "artifacts_rejected",
        "label": "Rejected",
        "unit": "count",
        "definition": (
            "Receipts in the selected period whose current artifact state is "
            "'rejected'. State transitions are not individually timestamped, so "
            "this is not an event-time rejection count."
        ),
        "source_of_truth": f"{ARTIFACT_SOURCE}; Artifact.state",
        "calculation": (
            "COUNT(*) WHERE created_at in period AND current state = 'rejected'"
        ),
        "reporting_period": SELECTED_PERIOD,
        "organization_scope": "single_organization",
    },
    "inspection_runs": {
        "id": "inspection_runs",
        "label": "Inspection runs",
        "unit": "count",
        "definition": (
            "Inspection runs created for this organization in the selected "
            "reporting period."
        ),
        "source_of_truth": INSPECTION_SOURCE,
        "calculation": (
            "COUNT(*) WHERE InspectionRun.created_at >= period start "
            "AND InspectionRun.created_at < period end"
        ),
        "reporting_period": SELECTED_PERIOD,
        "organization_scope": "single_organization",
    },
    "inspection_failures": {
        "id": "inspection_failures",
        "label": "Inspection failures",
        "unit": "count",
        "definition": (
            "Inspection runs created in the selected period whose current state "
            "is 'failed'."
        ),
        "source_of_truth": f"{INSPECTION_SOURCE}; InspectionRun.state",
        "calculation": (
            "COUNT(*) WHERE created_at in period AND current state = 'failed'"
        ),
        "reporting_period": SELECTED_PERIOD,
        "organization_scope": "single_organization",
    },
    "readiness_assessments": {
        "id": "readiness_assessments",
        "label": "Readiness assessments",
        "unit": "count",
        "definition": (
            "Stored readiness decisions for the declared purpose and selected "
            "period, grouped by their authoritative outcome."
        ),
        "source_of_truth": READINESS_SOURCE,
        "calculation": (
            "COUNT(*) WHERE organization_id matches, purpose matches, and "
            "created_at falls within the selected period; group by outcome"
        ),
        "reporting_period": SELECTED_PERIOD,
        "organization_scope": "single_organization",
    },
    "pending_scan": {
        "id": "pending_scan",
        "label": "Pending scan",
        "unit": "count",
        "definition": (
            "Artifacts currently in upload reservation, quarantine or scanning "
            "state across the organization. This is a current snapshot, not a "
            "period total."
        ),
        "source_of_truth": f"{ARTIFACT_SOURCE}; Artifact.state",
        "calculation": (
            "COUNT(*) WHERE current state IN "
            "('uploading', 'quarantined', 'scanning')"
        ),
        "reporting_period": CURRENT_SNAPSHOT,
        "organization_scope": "single_organization",
    },
    "awaiting_approval": {
        "id": "awaiting_approval",
        "label": "Awaiting approval",
        "unit": "count",
        "definition": (
            "Artifacts currently scanner-cleared ('clean') and awaiting a human "
            "approval decision across the organization."
        ),
        "source_of_truth": f"{ARTIFACT_SOURCE}; Artifact.state",
        "calculation": "COUNT(*) WHERE current state = 'clean'",
        "reporting_period": CURRENT_SNAPSHOT,
        "organization_scope": "single_organization",
    },
    "failed_now": {
        "id": "failed_now",
        "label": "Failed now",
        "unit": "count",
        "definition": (
            "Artifacts currently in 'failed' state across the organization. "
            "This is a current snapshot, not a period total."
        ),
        "source_of_truth": f"{ARTIFACT_SOURCE}; Artifact.state",
        "calculation": "COUNT(*) WHERE current state = 'failed'",
        "reporting_period": CURRENT_SNAPSHOT,
        "organization_scope": "single_organization",
    },
    "artifacts_without_scanner_metadata": {
        "id": "artifacts_without_scanner_metadata",
        "label": "Scanner metadata gaps",
        "unit": "count",
        "definition": (
            "Scanner-cleared or approved receipts in the period with a blank "
            "scanner name or scanner version. These records are reported as a "
            "data-quality gap, not silently treated as complete."
        ),
        "source_of_truth": (
            f"{ARTIFACT_SOURCE}; Artifact.scanner_name, "
            "Artifact.scanner_version"
        ),
        "calculation": (
            "COUNT(*) WHERE current state IN ('clean', 'approved') AND "
            "(scanner_name = '' OR scanner_version = '')"
        ),
        "reporting_period": SELECTED_PERIOD,
        "organization_scope": "single_organization",
    },
    "completed_inspections_without_timing": {
        "id": "completed_inspections_without_timing",
        "label": "Completed inspections missing timing",
        "unit": "count",
        "definition": (
            "Completed inspection runs in the period with a missing start or "
            "finish timestamp."
        ),
        "source_of_truth": (
            f"{INSPECTION_SOURCE}; InspectionRun.started_at, "
            "InspectionRun.finished_at"
        ),
        "calculation": (
            "COUNT(*) WHERE current state = 'completed' AND "
            "(started_at IS NULL OR finished_at IS NULL)"
        ),
        "reporting_period": SELECTED_PERIOD,
        "organization_scope": "single_organization",
    },
}

SUMMARY_METRIC_ORDER = (
    "artifacts_received",
    "artifact_bytes_received",
    "artifacts_scanner_cleared",
    "artifacts_approved",
    "artifacts_failed",
    "artifacts_rejected",
    "inspection_runs",
    "inspection_failures",
    "readiness_assessments",
)
ATTENTION_METRIC_ORDER = (
    "pending_scan",
    "awaiting_approval",
    "failed_now",
)
DATA_QUALITY_METRIC_ORDER = (
    "artifacts_without_scanner_metadata",
    "completed_inspections_without_timing",
)
ALL_METRIC_ORDER = (
    *SUMMARY_METRIC_ORDER,
    *ATTENTION_METRIC_ORDER,
    *DATA_QUALITY_METRIC_ORDER,
)


def enrich_metric_definitions(metric_ids, *, period, generated_at):
    """Attach runtime period, freshness and scope references to definitions."""

    enriched = []
    for metric_id in metric_ids:
        definition = dict(METRIC_DEFINITIONS[metric_id])
        definition["reporting_period_detail"] = (
            dict(period)
            if definition["reporting_period"] == SELECTED_PERIOD
            else {"kind": CURRENT_SNAPSHOT, "as_of": generated_at}
        )
        definition["freshness_reference"] = "response.freshness.generated_at"
        definition["organization_scope_detail"] = {
            "scope": "single_organization",
            "organization_id": period["organization_id"],
        }
        enriched.append(definition)
    return enriched


# --- Phase 3: readiness drill-down and trust/evidence ----------------------

CLAIM_SOURCE = "evidence.Claim.organization_id and evidence.Claim.created_at"
CLAIM_STATUS_SOURCE = (
    "evidence.ClaimAssessment (append-only), latest assessment per claim"
)
CLAIM_EVIDENCE_LINK_SOURCE = (
    "evidence.ClaimEvidenceLink relation supports/contradicts/context"
)
EVIDENCE_SOURCE = (
    "evidence.EvidenceItem.organization_id and EvidenceItem.created_at"
)
READINESS_SNAPSHOT_SOURCE = (
    "readiness.ReadinessAssessment.snapshot (immutable stored snapshot)"
)

METRIC_DEFINITIONS.update(
    {
        "readiness_eligible_assessments": {
            "id": "readiness_eligible_assessments",
            "label": "Eligible",
            "unit": "count",
            "definition": (
                "Stored assessments in the selected period and declared "
                "purpose whose authoritative outcome is 'eligible'."
            ),
            "source_of_truth": READINESS_SOURCE,
            "calculation": "COUNT(*) WHERE outcome = 'eligible'",
            "reporting_period": SELECTED_PERIOD,
            "organization_scope": "single_organization",
        },
        "readiness_conditional_assessments": {
            "id": "readiness_conditional_assessments",
            "label": "Eligible with conditions",
            "unit": "count",
            "definition": (
                "Stored assessments in the selected period and declared "
                "purpose whose authoritative outcome is 'eligible with "
                "conditions'."
            ),
            "source_of_truth": READINESS_SOURCE,
            "calculation": (
                "COUNT(*) WHERE outcome = 'eligible_with_conditions'"
            ),
            "reporting_period": SELECTED_PERIOD,
            "organization_scope": "single_organization",
        },
        "readiness_review_assessments": {
            "id": "readiness_review_assessments",
            "label": "Requires human review",
            "unit": "count",
            "definition": (
                "Stored assessments in the selected period and declared "
                "purpose whose authoritative outcome is 'requires human "
                "review'."
            ),
            "source_of_truth": READINESS_SOURCE,
            "calculation": "COUNT(*) WHERE outcome = 'requires_human_review'",
            "reporting_period": SELECTED_PERIOD,
            "organization_scope": "single_organization",
        },
        "readiness_blocked_assessments": {
            "id": "readiness_blocked_assessments",
            "label": "Blocked",
            "unit": "count",
            "definition": (
                "Stored assessments in the selected period and declared "
                "purpose whose authoritative outcome is 'blocked'."
            ),
            "source_of_truth": READINESS_SOURCE,
            "calculation": "COUNT(*) WHERE outcome = 'blocked'",
            "reporting_period": SELECTED_PERIOD,
            "organization_scope": "single_organization",
        },
        "readiness_insufficient_assessments": {
            "id": "readiness_insufficient_assessments",
            "label": "Insufficient evidence",
            "unit": "count",
            "definition": (
                "Stored assessments in the selected period and declared "
                "purpose whose authoritative outcome is 'insufficient "
                "evidence'."
            ),
            "source_of_truth": READINESS_SOURCE,
            "calculation": "COUNT(*) WHERE outcome = 'insufficient_evidence'",
            "reporting_period": SELECTED_PERIOD,
            "organization_scope": "single_organization",
        },
        "readiness_versions": {
            "id": "readiness_versions",
            "label": "Dataset versions assessed",
            "unit": "count",
            "definition": (
                "Distinct dataset versions with at least one stored "
                "assessment for the declared purpose in the selected period."
            ),
            "source_of_truth": f"{READINESS_SOURCE}; dataset_version_id",
            "calculation": "COUNT(DISTINCT dataset_version_id)",
            "reporting_period": SELECTED_PERIOD,
            "organization_scope": "single_organization",
        },
        "readiness_latest_assessments": {
            "id": "readiness_latest_assessments",
            "label": "Latest assessments shown",
            "unit": "count",
            "definition": (
                "Latest stored assessment per dataset version within the "
                "selected period and declared purpose. The drill-down list is "
                "bounded; when truncated the response marks itself partial."
            ),
            "source_of_truth": READINESS_SOURCE,
            "calculation": (
                "Latest created_at per dataset_version_id, capped at 100 "
                "versions"
            ),
            "reporting_period": SELECTED_PERIOD,
            "organization_scope": "single_organization",
        },
        "readiness_blocker_occurrences": {
            "id": "readiness_blocker_occurrences",
            "label": "Blocker codes",
            "unit": "count",
            "definition": (
                "Total blocker code occurrences recorded in the latest "
                "assessment shown per dataset version. This is a frequency of "
                "stored rule codes, not a readiness score."
            ),
            "source_of_truth": READINESS_SNAPSHOT_SOURCE,
            "calculation": "SUM(number of snapshot.blockers entries)",
            "reporting_period": SELECTED_PERIOD,
            "organization_scope": "single_organization",
        },
        "readiness_missing_evidence_occurrences": {
            "id": "readiness_missing_evidence_occurrences",
            "label": "Missing evidence codes",
            "unit": "count",
            "definition": (
                "Total missing-evidence code occurrences recorded in the "
                "latest assessment shown per dataset version."
            ),
            "source_of_truth": READINESS_SNAPSHOT_SOURCE,
            "calculation": "SUM(number of snapshot.missing_evidence entries)",
            "reporting_period": SELECTED_PERIOD,
            "organization_scope": "single_organization",
        },
        "readiness_review_reason_occurrences": {
            "id": "readiness_review_reason_occurrences",
            "label": "Review reason codes",
            "unit": "count",
            "definition": (
                "Total human-review reason code occurrences recorded in the "
                "latest assessment shown per dataset version."
            ),
            "source_of_truth": READINESS_SNAPSHOT_SOURCE,
            "calculation": (
                "SUM(number of snapshot.human_review_reasons entries)"
            ),
            "reporting_period": SELECTED_PERIOD,
            "organization_scope": "single_organization",
        },
        "readiness_snapshot_integrity_gaps": {
            "id": "readiness_snapshot_integrity_gaps",
            "label": "Snapshot integrity gaps",
            "unit": "count",
            "definition": (
                "Latest assessments shown whose stored snapshot checksum does "
                "not match a checksum recomputed over the stored snapshot. "
                "This detects stored-data integrity, not readiness errors."
            ),
            "source_of_truth": (
                f"{READINESS_SNAPSHOT_SOURCE}; "
                "ReadinessAssessment.checksum_sha256"
            ),
            "calculation": (
                "COUNT(*) WHERE stored checksum != SHA-256(canonical snapshot)"
            ),
            "reporting_period": SELECTED_PERIOD,
            "organization_scope": "single_organization",
        },
        "readiness_incomplete_engine_metadata": {
            "id": "readiness_incomplete_engine_metadata",
            "label": "Incomplete engine metadata",
            "unit": "count",
            "definition": (
                "Latest assessments shown with a blank engine or profile "
                "version. Reported as a data-quality gap."
            ),
            "source_of_truth": (
                f"{READINESS_SOURCE}; ReadinessAssessment.engine_version, "
                "ReadinessAssessment.profile_version"
            ),
            "calculation": (
                "COUNT(*) WHERE engine_version = '' OR profile_version = ''"
            ),
            "reporting_period": SELECTED_PERIOD,
            "organization_scope": "single_organization",
        },
        "readiness_assessments_missing_checksum": {
            "id": "readiness_assessments_missing_checksum",
            "label": "Assessments missing checksum",
            "unit": "count",
            "definition": (
                "Stored assessments in the selected period with a blank "
                "snapshot checksum."
            ),
            "source_of_truth": f"{READINESS_SOURCE}; checksum_sha256",
            "calculation": "COUNT(*) WHERE checksum_sha256 = ''",
            "reporting_period": SELECTED_PERIOD,
            "organization_scope": "single_organization",
        },
        "claims_received": {
            "id": "claims_received",
            "label": "Claims received",
            "unit": "count",
            "definition": (
                "Claims created for this organization in the selected period."
            ),
            "source_of_truth": CLAIM_SOURCE,
            "calculation": (
                "COUNT(*) WHERE Claim.created_at >= period start "
                "AND Claim.created_at < period end"
            ),
            "reporting_period": SELECTED_PERIOD,
            "organization_scope": "single_organization",
        },
        "claims_verified": {
            "id": "claims_verified",
            "label": "Verified",
            "unit": "count",
            "definition": (
                "Claims received in the period whose latest append-only "
                "assessment status is 'verified'. Verification requires "
                "recorded human review and linked evidence."
            ),
            "source_of_truth": CLAIM_STATUS_SOURCE,
            "calculation": (
                "COUNT(*) WHERE latest assessment status = 'verified'"
            ),
            "reporting_period": SELECTED_PERIOD,
            "organization_scope": "single_organization",
        },
        "claims_corroborated": {
            "id": "claims_corroborated",
            "label": "Corroborated",
            "unit": "count",
            "definition": (
                "Claims received in the period whose latest append-only "
                "assessment status is 'corroborated'."
            ),
            "source_of_truth": CLAIM_STATUS_SOURCE,
            "calculation": (
                "COUNT(*) WHERE latest assessment status = 'corroborated'"
            ),
            "reporting_period": SELECTED_PERIOD,
            "organization_scope": "single_organization",
        },
        "claims_unverified": {
            "id": "claims_unverified",
            "label": "Unverified (declared)",
            "unit": "count",
            "definition": (
                "Claims received in the period with no assessment decision "
                "(latest status 'submitted'). These are declarations and must "
                "not be presented as verified facts."
            ),
            "source_of_truth": CLAIM_STATUS_SOURCE,
            "calculation": (
                "COUNT(*) WHERE latest assessment status = 'submitted' or no "
                "assessment exists"
            ),
            "reporting_period": SELECTED_PERIOD,
            "organization_scope": "single_organization",
        },
        "claims_disputed": {
            "id": "claims_disputed",
            "label": "Disputed",
            "unit": "count",
            "definition": (
                "Claims received in the period whose latest assessment status "
                "is 'disputed'."
            ),
            "source_of_truth": CLAIM_STATUS_SOURCE,
            "calculation": (
                "COUNT(*) WHERE latest assessment status = 'disputed'"
            ),
            "reporting_period": SELECTED_PERIOD,
            "organization_scope": "single_organization",
        },
        "claims_rejected": {
            "id": "claims_rejected",
            "label": "Rejected",
            "unit": "count",
            "definition": (
                "Claims received in the period whose latest assessment status "
                "is 'rejected'."
            ),
            "source_of_truth": CLAIM_STATUS_SOURCE,
            "calculation": (
                "COUNT(*) WHERE latest assessment status = 'rejected'"
            ),
            "reporting_period": SELECTED_PERIOD,
            "organization_scope": "single_organization",
        },
        "claims_expired": {
            "id": "claims_expired",
            "label": "Expired",
            "unit": "count",
            "definition": (
                "Claims received in the period whose latest assessment status "
                "is 'expired'."
            ),
            "source_of_truth": CLAIM_STATUS_SOURCE,
            "calculation": (
                "COUNT(*) WHERE latest assessment status = 'expired'"
            ),
            "reporting_period": SELECTED_PERIOD,
            "organization_scope": "single_organization",
        },
        "claims_superseded": {
            "id": "claims_superseded",
            "label": "Superseded",
            "unit": "count",
            "definition": (
                "Claims received in the period whose latest assessment status "
                "is 'superseded'."
            ),
            "source_of_truth": CLAIM_STATUS_SOURCE,
            "calculation": (
                "COUNT(*) WHERE latest assessment status = 'superseded'"
            ),
            "reporting_period": SELECTED_PERIOD,
            "organization_scope": "single_organization",
        },
        "claims_with_supporting_evidence": {
            "id": "claims_with_supporting_evidence",
            "label": "With supporting evidence",
            "unit": "count",
            "definition": (
                "Claims received in the period with at least one recorded "
                "evidence link whose relation is 'supports'."
            ),
            "source_of_truth": CLAIM_EVIDENCE_LINK_SOURCE,
            "calculation": (
                "COUNT(*) WHERE EXISTS supporting ClaimEvidenceLink"
            ),
            "reporting_period": SELECTED_PERIOD,
            "organization_scope": "single_organization",
        },
        "claims_without_supporting_evidence": {
            "id": "claims_without_supporting_evidence",
            "label": "Without supporting evidence",
            "unit": "count",
            "definition": (
                "Claims received in the period with no recorded 'supports' "
                "evidence link. Reported as a trust gap, not an inference "
                "about the claim."
            ),
            "source_of_truth": CLAIM_EVIDENCE_LINK_SOURCE,
            "calculation": (
                "COUNT(*) WHERE NOT EXISTS supporting ClaimEvidenceLink"
            ),
            "reporting_period": SELECTED_PERIOD,
            "organization_scope": "single_organization",
        },
        "claims_with_contradicting_evidence": {
            "id": "claims_with_contradicting_evidence",
            "label": "With contradicting evidence",
            "unit": "count",
            "definition": (
                "Claims received in the period with at least one recorded "
                "evidence link whose relation is 'contradicts'. This is a "
                "recorded signal, not a final conclusion."
            ),
            "source_of_truth": CLAIM_EVIDENCE_LINK_SOURCE,
            "calculation": (
                "COUNT(*) WHERE EXISTS contradicting ClaimEvidenceLink"
            ),
            "reporting_period": SELECTED_PERIOD,
            "organization_scope": "single_organization",
        },
        "claims_accepted_without_support": {
            "id": "claims_accepted_without_support",
            "label": "Accepted without support",
            "unit": "count",
            "definition": (
                "Claims received in the period whose latest status is "
                "verified or corroborated but which have no recorded "
                "supporting evidence link. Reported as a trust gap."
            ),
            "source_of_truth": (
                f"{CLAIM_STATUS_SOURCE}; {CLAIM_EVIDENCE_LINK_SOURCE}"
            ),
            "calculation": (
                "COUNT(*) WHERE latest status IN ('verified','corroborated') "
                "AND no supporting ClaimEvidenceLink"
            ),
            "reporting_period": SELECTED_PERIOD,
            "organization_scope": "single_organization",
        },
        "claims_with_context_only": {
            "id": "claims_with_context_only",
            "label": "Context-only evidence",
            "unit": "count",
            "definition": (
                "Claims received in the period with at least one 'context' "
                "evidence link but no supporting or contradicting link."
            ),
            "source_of_truth": CLAIM_EVIDENCE_LINK_SOURCE,
            "calculation": (
                "COUNT(*) WHERE context link exists AND no supports/contradicts"
            ),
            "reporting_period": SELECTED_PERIOD,
            "organization_scope": "single_organization",
        },
        "claims_without_any_evidence": {
            "id": "claims_without_any_evidence",
            "label": "No evidence links",
            "unit": "count",
            "definition": (
                "Claims received in the period with no supporting, "
                "contradicting or context evidence link."
            ),
            "source_of_truth": CLAIM_EVIDENCE_LINK_SOURCE,
            "calculation": (
                "COUNT(*) WHERE no ClaimEvidenceLink of any relation exists"
            ),
            "reporting_period": SELECTED_PERIOD,
            "organization_scope": "single_organization",
        },
        "verified_claims_with_contradiction": {
            "id": "verified_claims_with_contradiction",
            "label": "Verified with contradiction",
            "unit": "count",
            "definition": (
                "Claims received in the period whose latest status is "
                "'verified' and which also have a recorded contradicting "
                "evidence link. Reported for review."
            ),
            "source_of_truth": (
                f"{CLAIM_STATUS_SOURCE}; {CLAIM_EVIDENCE_LINK_SOURCE}"
            ),
            "calculation": (
                "COUNT(*) WHERE latest status = 'verified' AND EXISTS "
                "contradicting ClaimEvidenceLink"
            ),
            "reporting_period": SELECTED_PERIOD,
            "organization_scope": "single_organization",
        },
        "corroborated_claims_with_contradiction": {
            "id": "corroborated_claims_with_contradiction",
            "label": "Corroborated with contradiction",
            "unit": "count",
            "definition": (
                "Claims received in the period whose latest status is "
                "'corroborated' and which also have a recorded contradicting "
                "evidence link. Reported for review."
            ),
            "source_of_truth": (
                f"{CLAIM_STATUS_SOURCE}; {CLAIM_EVIDENCE_LINK_SOURCE}"
            ),
            "calculation": (
                "COUNT(*) WHERE latest status = 'corroborated' AND EXISTS "
                "contradicting ClaimEvidenceLink"
            ),
            "reporting_period": SELECTED_PERIOD,
            "organization_scope": "single_organization",
        },
        "evidence_items_received": {
            "id": "evidence_items_received",
            "label": "Evidence items received",
            "unit": "count",
            "definition": (
                "Evidence item records created for this organization in the "
                "selected period."
            ),
            "source_of_truth": EVIDENCE_SOURCE,
            "calculation": (
                "COUNT(*) WHERE EvidenceItem.created_at in selected period"
            ),
            "reporting_period": SELECTED_PERIOD,
            "organization_scope": "single_organization",
        },
        "claim_assessments_recorded": {
            "id": "claim_assessments_recorded",
            "label": "Claim assessments recorded",
            "unit": "count",
            "definition": (
                "Append-only claim assessments recorded for this "
                "organization's claims in the selected period."
            ),
            "source_of_truth": (
                "evidence.ClaimAssessment.created_at through Claim."
                "organization_id"
            ),
            "calculation": (
                "COUNT(*) WHERE ClaimAssessment.created_at in selected period"
            ),
            "reporting_period": SELECTED_PERIOD,
            "organization_scope": "single_organization",
        },
        "evidence_items_missing_checksum": {
            "id": "evidence_items_missing_checksum",
            "label": "Evidence missing checksum",
            "unit": "count",
            "definition": (
                "Evidence items received in the period with a blank SHA-256 "
                "checksum. Reported as a data-quality gap, not repaired."
            ),
            "source_of_truth": f"{EVIDENCE_SOURCE}; checksum_sha256",
            "calculation": (
                "COUNT(*) WHERE EvidenceItem.checksum_sha256 = ''"
            ),
            "reporting_period": SELECTED_PERIOD,
            "organization_scope": "single_organization",
        },
    }
)

READINESS_SUMMARY_METRIC_ORDER = (
    "readiness_assessments",
    "readiness_versions",
    "readiness_latest_assessments",
    "readiness_eligible_assessments",
    "readiness_conditional_assessments",
    "readiness_review_assessments",
    "readiness_blocked_assessments",
    "readiness_insufficient_assessments",
    "readiness_blocker_occurrences",
    "readiness_missing_evidence_occurrences",
    "readiness_review_reason_occurrences",
)
READINESS_DATA_QUALITY_METRIC_ORDER = (
    "readiness_snapshot_integrity_gaps",
    "readiness_incomplete_engine_metadata",
    "readiness_assessments_missing_checksum",
)
READINESS_METRIC_ORDER = (
    *READINESS_SUMMARY_METRIC_ORDER,
    *READINESS_DATA_QUALITY_METRIC_ORDER,
)

TRUST_SUMMARY_METRIC_ORDER = (
    "claims_received",
    "claims_verified",
    "claims_corroborated",
    "claims_unverified",
    "claims_disputed",
    "claims_rejected",
    "claims_expired",
    "claims_superseded",
    "evidence_items_received",
    "claim_assessments_recorded",
)
TRUST_COVERAGE_METRIC_ORDER = (
    "claims_with_supporting_evidence",
    "claims_without_supporting_evidence",
    "claims_with_contradicting_evidence",
    "claims_accepted_without_support",
    "claims_with_context_only",
    "claims_without_any_evidence",
    "verified_claims_with_contradiction",
    "corroborated_claims_with_contradiction",
)
TRUST_DATA_QUALITY_METRIC_ORDER = ("evidence_items_missing_checksum",)
TRUST_METRIC_ORDER = (
    *TRUST_SUMMARY_METRIC_ORDER,
    *TRUST_COVERAGE_METRIC_ORDER,
    *TRUST_DATA_QUALITY_METRIC_ORDER,
)
