from django.db import transaction
from rest_framework.exceptions import ValidationError

from .models import ResearchExecution, ExecutionAttempt, ExecutionEvent


@transaction.atomic
def queue_execution(execution_id, actor):
    """Create a durable queued attempt. This function deliberately does not dispatch or execute code."""
    execution = ResearchExecution.objects.select_for_update().get(pk=execution_id)
    if execution.state != ResearchExecution.State.PLANNED:
        raise ValidationError("Only planned executions can be queued.")
    if execution.snapshot_sha256 != execution.snapshot.manifest_sha256:
        raise ValidationError("The selected research snapshot checksum has changed.")
    if execution.environment_sha256 != execution.environment.profile_sha256:
        raise ValidationError("The selected environment checksum has changed.")

    attempt = ExecutionAttempt.objects.create(
        execution=execution,
        attempt_number=1,
        snapshot_sha256=execution.snapshot_sha256,
        environment_sha256=execution.environment_sha256,
    )
    execution.state = ResearchExecution.State.QUEUED
    execution.save(update_fields=["state"])
    ExecutionEvent.objects.create(
        execution=execution,
        attempt=attempt,
        event_type="execution.queued",
        actor_type="user",
        actor_identity=str(actor.pk),
        metadata={"attempt_number": 1},
    )
    return execution, attempt
