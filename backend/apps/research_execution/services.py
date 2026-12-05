from django.db import transaction
from rest_framework.exceptions import ValidationError
from datetime import timedelta
from django.utils import timezone

from apps.organizations.models import Membership
from apps.policy.services import evaluate_access, simulate_access
from apps.projects.models import ProjectDataset
from .models import ResearchExecution, ExecutionAttempt, ExecutionEvent


@transaction.atomic
def revalidate_research_execution_authorization(attempt_id, actor, purpose, request=None):
    """Future dispatch/worker entry point must call this while holding the attempt lock."""
    attempt = ExecutionAttempt.objects.select_for_update(of=("self",)).select_related(
        "execution",
        "execution__project",
        "execution__snapshot",
        "execution__environment",
        "policy_decision",
    ).get(pk=attempt_id)
    execution = attempt.execution
    if attempt.state not in {
        ExecutionAttempt.State.QUEUED,
        ExecutionAttempt.State.CLAIMED,
        ExecutionAttempt.State.RUNNING,
    }:
        return None
    if not Membership.objects.filter(
        organization=execution.project.organization,
        user=actor,
        is_active=True,
    ).exclude(role=Membership.Role.AUDITOR).exists():
        return None
    if not attempt.policy_decision_id:
        return None
    if attempt.purpose and attempt.purpose != purpose:
        return None
    original_decision = attempt.policy_decision
    if (
        not original_decision.allowed
        or original_decision.organization_id != execution.project.organization_id
        or original_decision.action != "research.execute"
        or original_decision.purpose != purpose
        or original_decision.subject_id != actor.pk
        or original_decision.matched_grant_id is None
    ):
        return None
    if execution.snapshot_sha256 != execution.snapshot.manifest_sha256:
        return None
    if execution.environment_sha256 != execution.environment.profile_sha256:
        return None
    if execution.snapshot.project_id != execution.project_id:
        return None
    if execution.environment.organization_id != execution.project.organization_id:
        return None

    scope_links = list(
        ProjectDataset.objects.select_related("dataset_version", "dataset_version__dataset")
        .filter(project=execution.project)
        .order_by("dataset_version_id")
    )
    if len(scope_links) != 1:
        return None
    dataset_version = scope_links[0].dataset_version
    manifest_versions = execution.snapshot.manifest.get("dataset_versions", [])
    pinned_ids = {
        str(item.get("version_id"))
        for item in manifest_versions
        if isinstance(item, dict) and item.get("version_id")
    }
    if not pinned_ids or str(dataset_version.pk) not in pinned_ids:
        return None

    decision = evaluate_access(
        actor=actor,
        dataset=dataset_version.dataset,
        action="research.execute",
        purpose=purpose,
        dataset_version=dataset_version,
        request=request,
    )
    if not decision.allowed:
        return None
    if attempt.policy_decision_id and (
        attempt.policy_decision.organization_id != execution.project.organization_id
        or attempt.policy_decision.dataset_version_id != dataset_version.pk
        or attempt.policy_decision.action != "research.execute"
        or attempt.policy_decision.purpose != purpose
        or attempt.policy_decision.subject_id != actor.pk
    ):
        return None
    return decision


@transaction.atomic
def claim_research_execution_attempt(attempt_id, actor, purpose, executor_identity, lease_token, request=None):
    """Fenced claim for a future dispatcher/worker; no public dispatch is added here."""
    attempt = ExecutionAttempt.objects.select_for_update().select_related("execution").get(pk=attempt_id)
    if attempt.state != ExecutionAttempt.State.QUEUED:
        return None
    decision = revalidate_research_execution_authorization(
        attempt_id=attempt_id,
        actor=actor,
        purpose=purpose,
        request=request,
    )
    if decision is None:
        return None
    now = timezone.now()
    attempt.state = ExecutionAttempt.State.CLAIMED
    attempt.executor_identity = executor_identity[:160]
    attempt.lease_token_sha256 = ExecutionAttempt.hash_lease_token(lease_token)
    attempt.lease_expires_at = now + timedelta(minutes=10)
    attempt.heartbeat_at = now
    attempt.started_at = now
    attempt.save(update_fields=[
        "state",
        "executor_identity",
        "lease_token_sha256",
        "lease_expires_at",
        "heartbeat_at",
        "started_at",
    ])
    ExecutionEvent.objects.create(
        execution=attempt.execution,
        attempt=attempt,
        event_type="execution.claimed",
        actor_type="executor",
        actor_identity=executor_identity[:160],
        metadata={
            "policy_decision_id": str(decision.pk),
            "purpose": purpose,
        },
    )
    return attempt


@transaction.atomic
def start_research_execution_attempt(attempt_id, actor, purpose, executor_identity, lease_token, request=None):
    """Revalidate lease and authorization immediately before worker execution."""
    attempt = ExecutionAttempt.objects.select_for_update().select_related("execution").get(pk=attempt_id)
    if attempt.state != ExecutionAttempt.State.CLAIMED:
        return None
    if attempt.executor_identity != executor_identity[:160]:
        return None
    if attempt.lease_token_sha256 != ExecutionAttempt.hash_lease_token(lease_token):
        return None
    if attempt.lease_expires_at is None or attempt.lease_expires_at <= timezone.now():
        attempt.state = ExecutionAttempt.State.LEASE_EXPIRED
        attempt.save(update_fields=["state"])
        return None
    decision = revalidate_research_execution_authorization(
        attempt_id=attempt_id,
        actor=actor,
        purpose=purpose,
        request=request,
    )
    if decision is None:
        return None
    attempt.state = ExecutionAttempt.State.RUNNING
    attempt.heartbeat_at = timezone.now()
    attempt.save(update_fields=["state", "heartbeat_at"])
    ExecutionEvent.objects.create(
        execution=attempt.execution,
        attempt=attempt,
        event_type="execution.started",
        actor_type="executor",
        actor_identity=executor_identity[:160],
        metadata={"policy_decision_id": str(decision.pk), "purpose": purpose},
    )
    return attempt


@transaction.atomic
def queue_execution(execution_id, actor, purpose="research_analysis", request=None):
    """Create a durable queued attempt. This function deliberately does not dispatch or execute code."""
    execution = ResearchExecution.objects.select_for_update().select_related(
        "project", "snapshot", "environment", "project__organization",
    ).get(pk=execution_id)
    if execution.state != ResearchExecution.State.PLANNED:
        raise ValidationError("Only planned executions can be queued.")
    if execution.snapshot_sha256 != execution.snapshot.manifest_sha256:
        raise ValidationError("The selected research snapshot checksum has changed.")
    if execution.environment_sha256 != execution.environment.profile_sha256:
        raise ValidationError("The selected environment checksum has changed.")
    if execution.snapshot.project_id != execution.project_id:
        raise ValidationError("The selected snapshot does not belong to this research project.")
    if execution.environment.organization_id != execution.project.organization_id:
        raise ValidationError("The execution environment does not belong to this project organisation.")
    if not Membership.objects.filter(
        organization=execution.project.organization,
        user=actor,
        is_active=True,
    ).exclude(role=Membership.Role.AUDITOR).exists():
        raise ValidationError("Only an active non-auditor organisation member can queue executions.")

    scope_links = list(
        ProjectDataset.objects.select_related("dataset_version", "dataset_version__dataset")
        .filter(project=execution.project)
        .order_by("dataset_version_id")
    )
    if len(scope_links) != 1:
        raise ValidationError("Research execution requires exactly one pinned dataset version.")
    scope = scope_links[0]
    dataset_version = scope.dataset_version
    manifest_versions = execution.snapshot.manifest.get("dataset_versions", [])
    pinned_ids = {
        str(item.get("version_id"))
        for item in manifest_versions
        if isinstance(item, dict) and item.get("version_id")
    }
    if pinned_ids and str(dataset_version.pk) not in pinned_ids:
        raise ValidationError("The execution snapshot does not pin the selected dataset version.")
    if not pinned_ids:
        raise ValidationError("The execution snapshot must declare its pinned dataset versions.")

    preview = simulate_access(
        actor=actor,
        dataset=dataset_version.dataset,
        action="research.execute",
        purpose=purpose,
        dataset_version=dataset_version,
    )
    if not preview["allowed"]:
        raise ValidationError(
            f"Research execution denied by policy: {preview['reason_code']}."
        )
    decision = evaluate_access(
        actor=actor,
        dataset=dataset_version.dataset,
        action="research.execute",
        purpose=purpose,
        dataset_version=dataset_version,
        request=request,
    )
    if not decision.allowed:
        raise ValidationError("Research execution policy decision is denied.")

    attempt = ExecutionAttempt.objects.create(
        execution=execution,
        attempt_number=1,
        snapshot_sha256=execution.snapshot_sha256,
        environment_sha256=execution.environment_sha256,
        policy_decision=decision,
        purpose=purpose,
    )
    execution.state = ResearchExecution.State.QUEUED
    execution.save(update_fields=["state"])
    ExecutionEvent.objects.create(
        execution=execution,
        attempt=attempt,
        event_type="execution.queued",
        actor_type="user",
        actor_identity=str(actor.pk),
        metadata={
            "attempt_number": 1,
            "policy_decision_id": str(decision.pk),
            "policy_version": decision.policy_version,
            "action": "research.execute",
            "purpose": purpose,
            "dataset_id": str(dataset_version.dataset_id),
            "dataset_version_id": str(dataset_version.pk),
            "snapshot_sha256": execution.snapshot_sha256,
        },
    )
    return execution, attempt
