import re

from apps.organizations.models import Membership
from apps.audit.services import record_event
from .models import AccessGrant, PolicyDecision

POLICY_VERSION = "sdix-policy-0.2"
BASELINE = {
    "dataset.metadata.read": {Membership.Role.OWNER, Membership.Role.ADMIN, Membership.Role.MEMBER, Membership.Role.AUDITOR},
    "dataset.metadata.update": {Membership.Role.OWNER, Membership.Role.ADMIN, Membership.Role.MEMBER},
    "dataset.upload": {Membership.Role.OWNER, Membership.Role.ADMIN, Membership.Role.MEMBER},
    "dataset.inspect": {Membership.Role.OWNER, Membership.Role.ADMIN, Membership.Role.MEMBER},
    "claim.create": {Membership.Role.OWNER, Membership.Role.ADMIN, Membership.Role.MEMBER},
    "evidence.create": {Membership.Role.OWNER, Membership.Role.ADMIN, Membership.Role.MEMBER},
    "claim.review": {Membership.Role.OWNER, Membership.Role.ADMIN, Membership.Role.AUDITOR},
    "audit.read": {Membership.Role.OWNER, Membership.Role.ADMIN, Membership.Role.AUDITOR},
    "inspection.run": {Membership.Role.OWNER, Membership.Role.ADMIN, Membership.Role.MEMBER},
    "finding.review": {Membership.Role.OWNER, Membership.Role.ADMIN, Membership.Role.MEMBER, Membership.Role.AUDITOR},
    "passport.create": {Membership.Role.OWNER, Membership.Role.ADMIN},
    "passport.read": {Membership.Role.OWNER, Membership.Role.ADMIN, Membership.Role.MEMBER, Membership.Role.AUDITOR},
}
GRANT_REQUIRED = set(AccessGrant.Action.values)
MAX_SIMULATION_GRANTS = 100


def simulate_access(*, actor, dataset, action, purpose, dataset_version=None):
    """
    Evaluate policy conditions without creating a PolicyDecision.

    This is an administrative preview only. Protected operations must call
    evaluate_access again immediately before execution.
    """
    organization = dataset.organization
    if dataset_version and dataset_version.dataset_id != dataset.pk:
        return {
            "allowed": False,
            "reason_code": "version_scope_mismatch",
            "explanation": "The selected version does not belong to this dataset.",
            "policy_version": POLICY_VERSION,
            "dry_run": True,
            "decision_will_be_recorded": False,
            "action": action,
            "purpose": purpose,
            "subject_user_id": str(actor.pk),
            "dataset_id": str(dataset.pk),
            "dataset_version_id": str(dataset_version.pk),
            "checks": [{"code": "version_belongs_to_dataset", "passed": False}],
            "candidate_grants": [],
            "candidate_grants_truncated": False,
            "_matched_grant": None,
        }

    membership = Membership.objects.filter(
        organization=organization,
        user=actor,
        is_active=True,
    ).first()

    if action in BASELINE:
        membership_found = membership is not None
        role_permitted = bool(membership and membership.role in BASELINE[action])
        allowed = membership_found and role_permitted
        reason = "tenant_role_allowed" if allowed else "tenant_membership_or_role_required"
        explanation = (
            f"The active organisation role '{membership.role}' permits this action."
            if allowed
            else "An active membership with a permitted role is required for this action."
        )
        return {
            "allowed": allowed,
            "reason_code": reason,
            "explanation": explanation,
            "policy_version": POLICY_VERSION,
            "dry_run": True,
            "decision_will_be_recorded": False,
            "action": action,
            "purpose": purpose,
            "subject_user_id": str(actor.pk),
            "dataset_id": str(dataset.pk),
            "dataset_version_id": str(dataset_version.pk) if dataset_version else None,
            "checks": [
                {"code": "active_tenant_membership", "passed": membership_found},
                {"code": "role_permitted", "passed": role_permitted},
            ],
            "candidate_grants": [],
            "candidate_grants_truncated": False,
            "_matched_grant": None,
        }

    if action not in GRANT_REQUIRED:
        return {
            "allowed": False,
            "reason_code": "unknown_action",
            "explanation": "The requested action is not recognised by this policy version.",
            "policy_version": POLICY_VERSION,
            "dry_run": True,
            "decision_will_be_recorded": False,
            "action": action,
            "purpose": purpose,
            "subject_user_id": str(actor.pk),
            "dataset_id": str(dataset.pk),
            "dataset_version_id": str(dataset_version.pk) if dataset_version else None,
            "checks": [{"code": "known_action", "passed": False}],
            "candidate_grants": [],
            "candidate_grants_truncated": False,
            "_matched_grant": None,
        }

    grants = list(
        AccessGrant.objects.filter(
            organization=organization,
            dataset=dataset,
            action=action,
        )
        .select_related("dataset_version", "subject_user", "subject_organization")
        .prefetch_related("events")
        .order_by("-created_at")[: MAX_SIMULATION_GRANTS + 1]
    )
    truncated = len(grants) > MAX_SIMULATION_GRANTS
    grants = grants[:MAX_SIMULATION_GRANTS]

    evaluated = []
    matched_grant = None
    for grant in grants:
        purpose_match = grant.purpose == purpose
        if grant.subject_user_id:
            subject_match = grant.subject_user_id == actor.pk
        else:
            subject_match = Membership.objects.filter(
                organization_id=grant.subject_organization_id,
                user=actor,
                is_active=True,
            ).exists()

        version_match = (
            grant.dataset_version_id is None
            or (
                dataset_version is not None
                and grant.dataset_version_id == dataset_version.pk
            )
        )
        lifecycle_status = grant.lifecycle_status
        status_match = lifecycle_status == "active"
        blockers = []
        if not purpose_match:
            blockers.append("purpose_mismatch")
        if not subject_match:
            blockers.append("subject_mismatch")
        if not version_match:
            blockers.append("version_scope_mismatch")
        if not status_match:
            blockers.append(f"grant_{lifecycle_status}")

        eligible = not blockers
        evaluated.append({
            "grant_id": str(grant.pk),
            "purpose": grant.purpose,
            "version_scope": "dataset" if grant.dataset_version_id is None else "specific_version",
            "lifecycle_status": lifecycle_status,
            "matches": {
                "purpose": purpose_match,
                "subject": subject_match,
                "version": version_match,
                "active": status_match,
            },
            "eligible": eligible,
            "blocked_by": blockers,
        })
        if eligible and matched_grant is None:
            matched_grant = grant

    allowed = matched_grant is not None
    matching_purpose = any(item["matches"]["purpose"] for item in evaluated)
    matching_subject = any(
        item["matches"]["purpose"] and item["matches"]["subject"]
        for item in evaluated
    )
    matching_version = any(
        item["matches"]["purpose"]
        and item["matches"]["subject"]
        and item["matches"]["version"]
        for item in evaluated
    )
    matching_active_scope = any(
        item["matches"]["purpose"]
        and item["matches"]["subject"]
        and item["matches"]["version"]
        and item["matches"]["active"]
        for item in evaluated
    )

    if allowed:
        reason = "active_grant"
        explanation = "An active grant matches this subject, action, purpose, and dataset version scope."
    elif not evaluated:
        reason = "matching_active_grant_required"
        explanation = "No grant for this action exists on this dataset."
    elif not matching_purpose:
        reason = "matching_active_grant_required"
        explanation = "A grant exists for this action, but none authorises the requested purpose."
    elif not matching_subject:
        reason = "matching_active_grant_required"
        explanation = "No grant for this purpose covers the selected user or an organisation the user belongs to."
    elif not matching_version:
        reason = "matching_active_grant_required"
        explanation = "The available grant does not cover the selected dataset version."
    elif not matching_active_scope:
        statuses = sorted({
            item["lifecycle_status"]
            for item in evaluated
            if item["matches"]["purpose"]
            and item["matches"]["subject"]
            and item["matches"]["version"]
        })
        explanation = "A grant matches the requested scope but is not active: " + ", ".join(statuses) + "."
        reason = "matching_active_grant_required"
    else:
        reason = "matching_active_grant_required"
        explanation = "No active grant satisfies every required policy condition."

    return {
        "allowed": allowed,
        "reason_code": reason,
        "explanation": explanation,
        "policy_version": POLICY_VERSION,
        "dry_run": True,
        "decision_will_be_recorded": False,
        "action": action,
        "purpose": purpose,
        "subject_user_id": str(actor.pk),
        "dataset_id": str(dataset.pk),
        "dataset_version_id": str(dataset_version.pk) if dataset_version else None,
        "checks": [
            {"code": "grant_for_action_found", "passed": bool(evaluated)},
            {"code": "purpose_match_found", "passed": matching_purpose},
            {"code": "subject_match_found", "passed": matching_subject},
            {"code": "version_scope_match_found", "passed": matching_version},
            {"code": "active_grant_found", "passed": matching_active_scope},
        ],
        "candidate_grants": evaluated,
        "candidate_grants_truncated": truncated,
        "_matched_grant": matched_grant,
    }


def evaluate_access(*, actor, dataset, action, purpose, dataset_version=None, request=None):
    """
    Persist an authorization decision using the same evaluator as simulation.
    This function should be called at the protected operation's execution point.
    """
    preview = simulate_access(
        actor=actor,
        dataset=dataset,
        action=action,
        purpose=purpose,
        dataset_version=dataset_version,
    )
    request_id = request.headers.get("X-Request-ID", "") if request else ""
    request_id = re.sub(r"[^a-zA-Z0-9._:-]", "", request_id)[:128]

    decision = PolicyDecision.objects.create(
        organization=dataset.organization,
        subject=actor,
        dataset=dataset,
        dataset_version=dataset_version,
        action=action,
        purpose=purpose,
        allowed=preview["allowed"],
        reason_code=preview["reason_code"],
        explanation=preview["explanation"],
        policy_version=POLICY_VERSION,
        matched_grant=preview["_matched_grant"],
        correlation_id=request_id,
    )
    record_event(
        organization=dataset.organization,
        actor=actor,
        event_type="policy.decision",
        target_type="policy_decision",
        target_id=decision.pk,
        request=request,
        metadata={"status": "allowed" if decision.allowed else "denied"},
    )
    return decision
