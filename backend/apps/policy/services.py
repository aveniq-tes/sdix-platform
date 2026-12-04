import re
from threading import Lock

from django.db import transaction
from django.db.models import OuterRef, Prefetch, Q, Subquery
from django.utils import timezone

from apps.organizations.models import Membership
from apps.audit.services import record_event
from .locking import acquire_grant_scope_lock
from .models import (
    AccessGrant,
    GrantEvent,
    PolicyDecision,
)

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


def _base_result(*, actor, dataset, action, purpose, dataset_version, allowed, reason, explanation, checks, candidates=None, truncated=False, matched_grant=None, candidate_count=0):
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
        "checks": checks,
        "candidate_grants": candidates or [],
        "candidate_grant_count": candidate_count,
        "candidate_grants_truncated": truncated,
        "_matched_grant": matched_grant,
    }


def simulate_access(*, actor, dataset, action, purpose, dataset_version=None, excluded_grant_ids=None, hypothetical_grant=None):
    """
    Preview policy conditions without creating a PolicyDecision.

    Authorization is determined with an unbounded, database-filtered query.
    The separately bounded candidate list is diagnostic only and must never
    change the allow/deny result.
    """
    organization = dataset.organization

    if dataset_version and dataset_version.dataset_id != dataset.pk:
        return _base_result(
            actor=actor,
            dataset=dataset,
            action=action,
            purpose=purpose,
            dataset_version=dataset_version,
            allowed=False,
            reason="version_scope_mismatch",
            explanation="The selected version does not belong to this dataset.",
            checks=[{"code": "version_belongs_to_dataset", "passed": False}],
        )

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
        return _base_result(
            actor=actor,
            dataset=dataset,
            action=action,
            purpose=purpose,
            dataset_version=dataset_version,
            allowed=allowed,
            reason=reason,
            explanation=explanation,
            checks=[
                {"code": "active_tenant_membership", "passed": membership_found},
                {"code": "role_permitted", "passed": role_permitted},
            ],
        )

    if action not in GRANT_REQUIRED:
        return _base_result(
            actor=actor,
            dataset=dataset,
            action=action,
            purpose=purpose,
            dataset_version=dataset_version,
            allowed=False,
            reason="unknown_action",
            explanation="The requested action is not recognised by this policy version.",
            checks=[{"code": "known_action", "passed": False}],
        )

    action_grants = AccessGrant.objects.filter(
        organization=organization,
        dataset=dataset,
        action=action,
    )
    if excluded_grant_ids:
        action_grants = action_grants.exclude(pk__in=excluded_grant_ids)
    purpose_grants = action_grants.filter(purpose=purpose)

    subject_match = (
        Q(subject_user=actor)
        | Q(
            subject_organization__memberships__user=actor,
            subject_organization__memberships__is_active=True,
        )
    )
    subject_grants = purpose_grants.filter(subject_match).distinct()

    if dataset_version is None:
        version_grants = subject_grants.filter(dataset_version__isnull=True)
    else:
        version_grants = subject_grants.filter(
            Q(dataset_version__isnull=True) | Q(dataset_version=dataset_version)
        )
    version_grants = version_grants.distinct()

    latest_event_type = Subquery(
        GrantEvent.objects.filter(grant_id=OuterRef("pk"))
        .order_by("-created_at", "-id")
        .values("event_type")[:1]
    )
    now = timezone.now()
    active_grants = (
        version_grants.annotate(_latest_event_type=latest_event_type)
        .filter(_latest_event_type=GrantEvent.EventType.APPROVED, starts_at__lte=now)
        .filter(Q(expires_at__isnull=True) | Q(expires_at__gt=now))
        .order_by("-created_at", "-id")
    )
    matched_grant = active_grants.first()

    has_action_grant = action_grants.exists()
    has_purpose_grant = purpose_grants.exists()
    has_subject_match = subject_grants.exists()
    has_version_match = version_grants.exists()
    hypothetical_matches = bool(
        hypothetical_grant
        and hypothetical_grant.get("subject_user_id") == actor.pk
        and hypothetical_grant.get("action") == action
        and hypothetical_grant.get("purpose") == purpose
        and (
            hypothetical_grant.get("dataset_version_id") is None
            or hypothetical_grant.get("dataset_version_id") == (dataset_version.pk if dataset_version else None)
        )
        and hypothetical_grant.get("starts_at", now) <= now
        and (
            hypothetical_grant.get("expires_at") is None
            or hypothetical_grant.get("expires_at") > now
        )
    )
    allowed = matched_grant is not None or hypothetical_matches

    if matched_grant is not None:
        reason = "active_grant"
        explanation = "An active grant matches this subject, action, purpose, and dataset version scope."
    elif hypothetical_matches:
        reason = "hypothetical_grant_matches"
        explanation = "The proposed grant would authorize this request if it were created, approved, and active."

    elif not has_action_grant:
        reason = "matching_active_grant_required"
        explanation = "No grant for this action exists on this dataset."
    elif not has_purpose_grant:
        reason = "matching_active_grant_required"
        explanation = "A grant exists for this action, but none authorises the requested purpose."
    elif not has_subject_match:
        reason = "matching_active_grant_required"
        explanation = "No grant for this purpose covers the selected user or an organisation the user belongs to."
    elif not has_version_match:
        reason = "matching_active_grant_required"
        explanation = "The available grant does not cover the selected dataset version."
    else:
        reason = "matching_active_grant_required"
        explanation = "A grant matches the requested scope but is pending, rejected, revoked, scheduled, or expired."

    # Candidate diagnostics are deliberately bounded. The full authorization
    # decision above is independent of this display limit.
    diagnostic_queryset = action_grants.select_related(
        "dataset_version", "subject_user", "subject_organization"
    ).prefetch_related(
        Prefetch(
            "events",
            queryset=GrantEvent.objects.order_by("-created_at", "-id"),
        )
    ).order_by("-created_at", "-id")

    candidate_count = diagnostic_queryset.count()
    diagnostic_grants = list(diagnostic_queryset[:MAX_SIMULATION_GRANTS])
    truncated = candidate_count > MAX_SIMULATION_GRANTS

    # Ensure a valid matching grant is visible even if it is older than the
    # bounded diagnostic window. This does not expose its evidence or basis.
    if matched_grant and all(item.pk != matched_grant.pk for item in diagnostic_grants):
        if len(diagnostic_grants) >= MAX_SIMULATION_GRANTS:
            diagnostic_grants[-1] = matched_grant
        else:
            diagnostic_grants.append(matched_grant)

    evaluated = []
    for grant in diagnostic_grants:
        purpose_match = grant.purpose == purpose
        if grant.subject_user_id:
            subject_match_for_grant = grant.subject_user_id == actor.pk
        else:
            subject_match_for_grant = Membership.objects.filter(
                organization_id=grant.subject_organization_id,
                user=actor,
                is_active=True,
            ).exists()

        version_match_for_grant = (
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
        if not subject_match_for_grant:
            blockers.append("subject_mismatch")
        if not version_match_for_grant:
            blockers.append("version_scope_mismatch")
        if not status_match:
            blockers.append(f"grant_{lifecycle_status}")

        evaluated.append({
            "grant_id": str(grant.pk),
            "purpose": grant.purpose,
            "version_scope": "dataset" if grant.dataset_version_id is None else "specific_version",
            "lifecycle_status": lifecycle_status,
            "matches": {
                "purpose": purpose_match,
                "subject": subject_match_for_grant,
                "version": version_match_for_grant,
                "active": status_match,
            },
            "eligible": not blockers,
            "blocked_by": blockers,
        })

    return _base_result(
        actor=actor,
        dataset=dataset,
        action=action,
        purpose=purpose,
        dataset_version=dataset_version,
        allowed=allowed,
        reason=reason,
        explanation=explanation,
        checks=[
            {"code": "grant_for_action_found", "passed": has_action_grant},
            {"code": "purpose_match_found", "passed": has_purpose_grant},
            {"code": "subject_match_found", "passed": has_subject_match},
            {"code": "version_scope_match_found", "passed": has_version_match},
            {"code": "active_grant_found", "passed": matched_grant is not None},
            {"code": "hypothetical_grant_matches", "passed": hypothetical_matches},
        ],
        candidates=evaluated,
        truncated=truncated,
        matched_grant=matched_grant,
        candidate_count=candidate_count,
    )


def _lock_settled_grant_selection(*, actor, dataset, action, purpose, dataset_version):
    """Lock each selected grant until the evaluation selection is stable.

    The scope advisory lock in ``evaluate_access`` already excludes application
    grant lifecycle writes.  Locking the final row as well defends against code
    paths that mutate a grant without taking the scope lock, and the bounded
    re-evaluation detects a selection change caused by any such writer.
    """
    preview = simulate_access(
        actor=actor,
        dataset=dataset,
        action=action,
        purpose=purpose,
        dataset_version=dataset_version,
    )
    locked_grant_ids = set()
    while True:
        matched_grant = preview["_matched_grant"]
        if matched_grant is None or matched_grant.pk in locked_grant_ids:
            return preview
        AccessGrant.objects.select_for_update().get(pk=matched_grant.pk)
        locked_grant_ids.add(matched_grant.pk)
        refreshed = simulate_access(
            actor=actor,
            dataset=dataset,
            action=action,
            purpose=purpose,
            dataset_version=dataset_version,
        )
        preview = refreshed
        refreshed_matched = refreshed["_matched_grant"]
        if refreshed_matched is None or refreshed_matched.pk == matched_grant.pk:
            return preview


@transaction.atomic
def evaluate_access(*, actor, dataset, action, purpose, dataset_version=None, request=None):
    """
    Persist an authorization decision using the same evaluator as simulation.
    Protected operations must call this at their execution point.

    The grant search scope is serialized before selection.  The decision and
    its audit event commit in the same transaction, and the scope lock is held
    until the caller's protected-operation transaction commits.
    """
    acquire_grant_scope_lock(
        organization_id=dataset.organization_id,
        dataset_id=dataset.pk,
        action=action,
        purpose=purpose,
    )
    preview = _lock_settled_grant_selection(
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


def _grant_persistence_operations():
    """Build audited grant operations with a closure-private authority.

    The registry and the issue/discard helpers are local to this factory, so no
    module-level function or dictionary can mint a valid persistence
    authorization.  The only verifier exported to the models is consume-only.
    This is an application-level boundary: privileged same-process code that
    deliberately introspects closures or monkey-patches this module is outside
    its threat model.
    """
    registry = {}
    registry_lock = Lock()

    def issue(*, model, instance, operation):
        capability = object()
        with registry_lock:
            registry[capability] = {
                "model": model,
                "instance": instance,
                "operation": operation,
            }
        return capability

    def consume(capability, *, model, instance, operation):
        """Consume an authorization for one exact model instance and operation."""
        try:
            with registry_lock:
                binding = registry.get(capability)
                if (
                    binding is None
                    or binding["model"] is not model
                    or binding["instance"] is not instance
                    or binding["operation"] != operation
                ):
                    if binding is not None:
                        registry.pop(capability, None)
                    return False
                registry.pop(capability, None)
                return True
        except TypeError:
            return False

    def discard(capability):
        with registry_lock:
            registry.pop(capability, None)

    @transaction.atomic
    def create_grant(*, organization, actor, request=None, **fields):
        """Create a pending grant through the serialized lifecycle boundary.

        The advisory scope lock is taken before the row is written.  Model-level
        validation still runs, and the audit event commits in the same
        transaction as the grant.  Persistence authorization is registered only
        for this specific grant object and service operation.
        """
        dataset = fields["dataset"]
        acquire_grant_scope_lock(
            organization_id=organization.pk,
            dataset_id=dataset.pk,
            action=fields["action"],
            purpose=fields["purpose"],
        )
        grant = AccessGrant(organization=organization, grantor=actor, **fields)
        authorization = issue(
            model=AccessGrant,
            instance=grant,
            operation="create_grant",
        )
        try:
            grant.save(_policy_persistence_capability=authorization)
        finally:
            discard(authorization)
        record_event(
            organization=organization,
            actor=actor,
            event_type="grant.created",
            target_type="access_grant",
            target_id=grant.pk,
            request=request,
            metadata={"status": "pending"},
        )
        return grant

    @transaction.atomic
    def change_grant_lifecycle(*, grant, event_type, actor, reason, request=None):
        """Append a validated lifecycle event and its audit evidence atomically.

        The scope lock is shared with ``evaluate_access`` and grant creation.
        The event model revalidates the transition while holding the grant row
        lock, so a stale serializer decision cannot be applied.  Persistence
        authorization is registered only for this specific event object and
        service operation.
        """
        acquire_grant_scope_lock(
            organization_id=grant.organization_id,
            dataset_id=grant.dataset_id,
            action=grant.action,
            purpose=grant.purpose,
        )
        event = GrantEvent(
            grant=grant,
            event_type=event_type,
            actor=actor,
            reason=reason,
        )
        authorization = issue(
            model=GrantEvent,
            instance=event,
            operation="change_grant_lifecycle",
        )
        try:
            event.save(_policy_persistence_capability=authorization)
        finally:
            discard(authorization)
        record_event(
            organization=grant.organization,
            actor=actor,
            event_type=f"grant.{event.event_type}",
            target_type="grant_event",
            target_id=event.pk,
            request=request,
            metadata={"status": event.event_type},
        )
        return event

    return create_grant, change_grant_lifecycle, consume


(
    create_grant,
    change_grant_lifecycle,
    _consume_grant_persistence_authorization,
) = _grant_persistence_operations()
