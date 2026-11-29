import secrets
from datetime import timedelta

from django.db import transaction, connection
from django.utils import timezone
from rest_framework.exceptions import NotFound, ValidationError

from .models import ResearchExecution
from .attempt_models import ExecutionAttempt, ExecutionEvent, ExecutorCredential


MIN_LEASE_SECONDS = 30
MAX_LEASE_SECONDS = 300


def _event(execution, attempt, event_type, credential, metadata=None):
    ExecutionEvent.objects.create(
        execution=execution,
        attempt=attempt,
        event_type=event_type,
        actor_type="executor",
        actor_identity=credential.prefix,
        metadata=metadata or {},
    )


@transaction.atomic
def claim_next_attempt(credential, lease_seconds=120):
    if not MIN_LEASE_SECONDS <= lease_seconds <= MAX_LEASE_SECONDS:
        raise ValidationError({"lease_seconds": f"Must be between {MIN_LEASE_SECONDS} and {MAX_LEASE_SECONDS}."})
    now = timezone.now()
    candidates = ExecutionAttempt.objects.filter(state=ExecutionAttempt.State.QUEUED, execution__state=ResearchExecution.State.QUEUED).order_by("created_at", "id")
    if connection.features.has_select_for_update_skip_locked:
        attempt = candidates.select_for_update(skip_locked=True).first()
    else:
        attempt = candidates.select_for_update().first()
    if attempt is None:
        return None
    execution = ResearchExecution.objects.select_for_update().get(pk=attempt.execution_id)
    # Re-check after acquiring the row locks; concurrent claimers may have changed it.
    attempt.refresh_from_db()
    if attempt.state != ExecutionAttempt.State.QUEUED or execution.state != ResearchExecution.State.QUEUED:
        return None
    lease_token = secrets.token_urlsafe(32)
    attempt.state = ExecutionAttempt.State.CLAIMED
    attempt.executor_identity = credential.prefix
    attempt.lease_token_sha256 = ExecutionAttempt.hash_lease_token(lease_token)
    attempt.lease_expires_at = now + timedelta(seconds=lease_seconds)
    attempt.heartbeat_at = now
    attempt.save()
    _event(execution, attempt, "execution.claimed", credential, {"lease_seconds": lease_seconds})
    return {
        "attempt_id": str(attempt.pk),
        "execution_id": str(execution.pk),
        "attempt_number": attempt.attempt_number,
        "snapshot_sha256": attempt.snapshot_sha256,
        "environment_sha256": attempt.environment_sha256,
        "lease_expires_at": attempt.lease_expires_at.isoformat(),
        "lease_token": lease_token,
        "entrypoint": execution.entrypoint,
    }


@transaction.atomic
def heartbeat_attempt(credential, attempt_id, lease_token, lease_seconds=120):
    if not MIN_LEASE_SECONDS <= lease_seconds <= MAX_LEASE_SECONDS:
        raise ValidationError({"lease_seconds": f"Must be between {MIN_LEASE_SECONDS} and {MAX_LEASE_SECONDS}."})
    try:
        attempt = ExecutionAttempt.objects.select_for_update().select_related("execution").get(pk=attempt_id)
    except ExecutionAttempt.DoesNotExist:
        raise NotFound("Execution attempt not found.")
    now = timezone.now()
    if attempt.executor_identity != credential.prefix:
        raise ValidationError("Attempt is leased to another executor.")
    if attempt.state not in {ExecutionAttempt.State.CLAIMED, ExecutionAttempt.State.RUNNING}:
        raise ValidationError("Attempt is not in a heartbeat-eligible state.")
    if not attempt.lease_expires_at or attempt.lease_expires_at <= now:
        raise ValidationError("Lease has expired.")
    if not secrets.compare_digest(attempt.lease_token_sha256, ExecutionAttempt.hash_lease_token(lease_token or "")):
        raise ValidationError("Invalid lease token.")
    attempt.heartbeat_at = now
    attempt.lease_expires_at = now + timedelta(seconds=lease_seconds)
    attempt.save(update_fields=["heartbeat_at", "lease_expires_at"])
    _event(attempt.execution, attempt, "execution.heartbeat", credential, {"lease_seconds": lease_seconds})
    return {"attempt_id": str(attempt.pk), "state": attempt.state, "execution_state": attempt.execution.state, "cancel_requested": attempt.execution.state == ResearchExecution.State.CANCELLING, "lease_expires_at": attempt.lease_expires_at.isoformat()}
