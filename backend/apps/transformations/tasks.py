from dataclasses import dataclass
from datetime import timedelta

from celery import shared_task
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.audit.services import record_event
from apps.organizations.models import Membership

from .models import TransformationExecution, TransformationOutboxEvent
from .services import execute_transformation

OUTBOX_MAX_ATTEMPTS = 12
OUTBOX_BASE_DELAY_SECONDS = 15
OUTBOX_MAX_DELAY_SECONDS = 15 * 60
RECOVERY_BATCH_SIZE = 100


def _retry_delay(attempt):
    return min(OUTBOX_BASE_DELAY_SECONDS * (2 ** max(0, attempt - 1)), OUTBOX_MAX_DELAY_SECONDS)


def _record_dead_letter(event):
    record_event(
        organization=event.execution.proposal.organization,
        actor=None,
        event_type="transformation.outbox.dead_lettered",
        target_type="transformation_outbox_event",
        target_id=event.pk,
        metadata={
            "status": event.status,
            "reason": "broker_dispatch_retry_limit_exceeded",
            "broker_attempts": event.attempts,
            "outbox_event_id": str(event.pk),
        },
    )


@shared_task(
    bind=True,
    name="sdix.transformations.execute",
    acks_late=True,
)
def execute_transformation_task(self, execution_id):
    return execute_transformation(execution_id=execution_id)


@shared_task(name="sdix.transformations.dispatch_outbox")
def dispatch_transformation_outbox_task(batch_size=100):
    """Publish durable transformation work with bounded broker retries."""
    now = timezone.now()
    event_ids = list(
        TransformationOutboxEvent.objects.filter(
            execution__state=TransformationExecution.State.QUEUED,
        ).filter(
            Q(status=TransformationOutboxEvent.Status.PENDING, next_attempt_at__lte=now)
            | Q(status=TransformationOutboxEvent.Status.PUBLISHED, next_attempt_at__lte=now)
        ).order_by("created_at").values_list("id", flat=True)[:max(1, min(int(batch_size), 1000))]
    )
    published = retried = dead = 0

    for event_id in event_ids:
        with transaction.atomic():
            event = (
                TransformationOutboxEvent.objects.select_for_update(of=("self",))
                .select_related("execution__proposal__organization", "execution__requested_by")
                .filter(
                    pk=event_id,
                    execution__state=TransformationExecution.State.QUEUED,
                ).filter(
                    Q(status=TransformationOutboxEvent.Status.PENDING, next_attempt_at__lte=timezone.now())
                    | Q(status=TransformationOutboxEvent.Status.PUBLISHED, next_attempt_at__lte=timezone.now())
                ).first()
            )
            if event is None:
                continue
            try:
                execute_transformation_task.apply_async(
                    args=[str(event.execution_id)],
                    queue="inspections",
                    task_id=f"transformation-outbox-{event.pk}",
                )
            except Exception:
                event.attempts += 1
                event.last_error = "broker_dispatch_failed"
                if event.attempts >= OUTBOX_MAX_ATTEMPTS:
                    event.status = TransformationOutboxEvent.Status.DEAD
                    dead += 1
                    _record_dead_letter(event)
                else:
                    event.status = (
                        TransformationOutboxEvent.Status.PUBLISHED
                        if event.publication_count
                        else TransformationOutboxEvent.Status.PENDING
                    )
                    event.next_attempt_at = timezone.now() + timedelta(seconds=_retry_delay(event.attempts))
                    retried += 1
                event.save(update_fields=["attempts", "last_error", "status", "next_attempt_at"])
            else:
                event.attempts = 0
                event.publication_count += 1
                event.status = TransformationOutboxEvent.Status.PUBLISHED
                event.published_at = timezone.now()
                event.next_attempt_at = event.published_at + timedelta(minutes=2)
                event.last_error = ""
                event.save(update_fields=["attempts", "publication_count", "status", "published_at", "next_attempt_at", "last_error"])
                published += 1

    return {"published": published, "retried": retried, "dead": dead}


@dataclass(frozen=True)
class RedriveResult:
    """Sanitized operational result for a dead-letter redrive request."""

    ok: bool
    code: str
    event_id: object = None
    event_status: str = ""
    execution_id: object = None
    execution_state: str = ""

    def __bool__(self):
        return self.ok


def redrive_transformation_outbox_event(*, event_id, actor, reason="", request=None):
    """Requeue a dead-lettered execution through an active owner/admin decision.

    The event row is locked and eligibility is rechecked in the transaction, so
    concurrent or repeated redrives cannot reset an already pending/published
    event.  Redrive only restores broker dispatch; worker claim revalidates
    approval, membership and policy and cannot bypass them.
    """
    reason = (reason or "").strip()
    with transaction.atomic():
        event = (
            TransformationOutboxEvent.objects.select_for_update(of=("self",))
            .select_related("execution__proposal__organization", "execution__requested_by")
            .filter(pk=event_id)
            .first()
        )
        if event is None:
            return RedriveResult(False, "event_not_found")
        organization = event.execution.proposal.organization
        result_identity = {
            "event_id": event.pk,
            "event_status": event.status,
            "execution_id": event.execution_id,
            "execution_state": event.execution.state,
        }
        if not Membership.objects.filter(
            organization=organization,
            user=actor,
            is_active=True,
            role__in=[Membership.Role.OWNER, Membership.Role.ADMIN],
        ).exists():
            return RedriveResult(False, "owner_or_admin_required", **result_identity)
        if event.status != TransformationOutboxEvent.Status.DEAD:
            return RedriveResult(False, f"event_{event.status}", **result_identity)
        if event.execution.state != TransformationExecution.State.QUEUED:
            return RedriveResult(
                False, f"execution_{event.execution.state}", **result_identity,
            )
        if not reason:
            return RedriveResult(False, "redrive_reason_required", **result_identity)

        previous_attempts = event.attempts
        previous_publication_count = event.publication_count
        event.status = TransformationOutboxEvent.Status.PENDING
        event.attempts = 0
        event.last_error = ""
        event.next_attempt_at = timezone.now()
        event.save(update_fields=["status", "attempts", "last_error", "next_attempt_at"])
        record_event(
            organization=organization,
            actor=actor,
            event_type="transformation.outbox.redriven",
            target_type="transformation_outbox_event",
            target_id=event.pk,
            request=request,
            metadata={
                "status": event.status,
                "reason": reason,
                "broker_attempts": previous_attempts,
                "publication_count": previous_publication_count,
                "outbox_event_id": str(event.pk),
            },
        )
        return RedriveResult(
            True,
            "redriven",
            event_id=event.pk,
            event_status=event.status,
            execution_id=event.execution_id,
            execution_state=event.execution.state,
        )


@shared_task(name="sdix.transformations.recover_stale")
def recover_stale_transformations_task(batch_size=RECOVERY_BATCH_SIZE):
    """Re-dispatch expired worker leases; execution claim fencing prevents duplicates."""
    now = timezone.now()
    execution_ids = list(
        TransformationExecution.objects.filter(
            state=TransformationExecution.State.RUNNING,
            lease_expires_at__lte=now,
        ).order_by("lease_expires_at").values_list("id", flat=True)[:max(1, min(int(batch_size), 1000))]
    )
    dispatched = 0
    for execution_id in execution_ids:
        execute_transformation_task.apply_async(
            args=[str(execution_id)],
            queue="inspections",
            task_id=f"transformation-recovery-{execution_id}-{int(now.timestamp())}",
        )
        dispatched += 1
    return {"dispatched": dispatched}


@shared_task(name="sdix.transformations.reconcile_storage")
def reconcile_transformation_storage_objects_task(batch_size=RECOVERY_BATCH_SIZE):
    """Reconcile old private output candidates without touching live references."""
    from .services import reconcile_transformation_storage_objects

    return reconcile_transformation_storage_objects(limit=batch_size)
