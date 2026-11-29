from datetime import timedelta

from celery import shared_task
from django.db import transaction
from django.utils import timezone

from apps.audit.services import record_event
from apps.intake.models import ArtifactScanOutboxEvent
from apps.intake.management.commands.scan_quarantine import (
    process_artifact,
    recover_stale_scans,
)

OUTBOX_MAX_ATTEMPTS = 12
OUTBOX_BASE_DELAY_SECONDS = 15
OUTBOX_MAX_DELAY_SECONDS = 15 * 60


@shared_task(name="sdix.intake.scan_artifact", acks_late=True)
def scan_quarantine_artifact_task(artifact_id):
    """Scan one quarantined artifact; state locking makes delivery idempotent."""
    return process_artifact(artifact_id)


def _record_dispatch_failure(event_id, exc):
    """Persist retry state and an audit event after broker publication fails."""
    with transaction.atomic():
        event = (
            ArtifactScanOutboxEvent.objects.select_for_update()
            .select_related("artifact__dataset_version__dataset")
            .filter(pk=event_id, status=ArtifactScanOutboxEvent.Status.DISPATCHING)
            .first()
        )
        if event is None:
            return "ignored"

        event.attempts += 1
        # Broker exception text can contain connection details or credentials.
        # Persist a stable classification rather than raw exception content.
        event.dispatching_at = None
        event.last_error = "broker_dispatch_failed"
        if event.attempts >= OUTBOX_MAX_ATTEMPTS:
            event.status = ArtifactScanOutboxEvent.Status.DEAD
            outcome = "dead"
            audit_type = "artifact.scan.dispatch_dead_lettered"
        else:
            delay = min(
                OUTBOX_BASE_DELAY_SECONDS * (2 ** (event.attempts - 1)),
                OUTBOX_MAX_DELAY_SECONDS,
            )
            event.next_attempt_at = timezone.now() + timedelta(seconds=delay)
            outcome = "retried"
            audit_type = "artifact.scan.dispatch_retry_scheduled"

        event.save(
            update_fields=[
                "attempts",
                "last_error",
                "status",
                "dispatching_at",
                "next_attempt_at",
            ]
        )
        record_event(
            organization=event.artifact.dataset_version.dataset.organization,
            actor=None,
            event_type=audit_type,
            target_type="artifact",
            target_id=event.artifact_id,
            metadata={"status": outcome},
        )
        return outcome


def _publish_scan_event(event_id, artifact_id):
    """Publish only after the outbox-selection transaction has committed.

    A crash after broker acceptance but before marking the event published can
    cause duplicate delivery. The artifact's row lock and scan token make that
    delivery safe; losing a task because its artifact transaction was uncommitted
    is not safe.
    """
    try:
        scan_quarantine_artifact_task.apply_async(
            args=[str(artifact_id)],
            queue="scanning",
            task_id=f"artifact-scan-outbox-{event_id}",
        )
    except Exception as exc:
        return _record_dispatch_failure(event_id, exc)

    with transaction.atomic():
        event = (
            ArtifactScanOutboxEvent.objects.select_for_update()
            .select_related("artifact__dataset_version__dataset")
            .filter(pk=event_id, status=ArtifactScanOutboxEvent.Status.DISPATCHING)
            .first()
        )
        if event is None:
            return "ignored"
        event.status = ArtifactScanOutboxEvent.Status.PUBLISHED
        event.dispatching_at = None
        event.published_at = timezone.now()
        event.last_error = ""
        event.save(update_fields=["status", "dispatching_at", "published_at", "last_error"])
        record_event(
            organization=event.artifact.dataset_version.dataset.organization,
            actor=None,
            event_type="artifact.scan.dispatched",
            target_type="artifact",
            target_id=event.artifact_id,
            metadata={"status": "published"},
        )
    return "published"


@shared_task(name="sdix.intake.dispatch_scan_outbox")
def dispatch_quarantine_scan_outbox_task(batch_size=100):
    """Schedule due scan events for publication after their DB locks are released."""
    now = timezone.now()
    event_ids = list(
        ArtifactScanOutboxEvent.objects.filter(
            status=ArtifactScanOutboxEvent.Status.PENDING,
            next_attempt_at__lte=now,
        ).order_by("created_at").values_list("id", flat=True)[:batch_size]
    )
    scheduled = 0

    for event_id in event_ids:
        with transaction.atomic():
            event = (
                ArtifactScanOutboxEvent.objects.select_for_update()
                .filter(
                    pk=event_id,
                    status=ArtifactScanOutboxEvent.Status.PENDING,
                    next_attempt_at__lte=timezone.now(),
                )
                .values("id", "artifact_id")
                .first()
            )
            if event is None:
                continue

            # Reserve the event before releasing the row lock. Without this
            # persisted claim, two dispatchers can both register on-commit
            # callbacks and publish the same pending event.
            ArtifactScanOutboxEvent.objects.filter(pk=event["id"]).update(
                status=ArtifactScanOutboxEvent.Status.DISPATCHING,
                dispatching_at=timezone.now(),
            )
            transaction.on_commit(
                lambda event_id=event["id"], artifact_id=event["artifact_id"]:
                    _publish_scan_event(event_id, artifact_id)
            )
            scheduled += 1

    # Actual publish/retry outcomes are persisted by the on-commit callbacks.
    return {"scheduled": scheduled}


@shared_task(name="sdix.intake.recover_stale_scans")
def recover_stale_quarantine_scans_task(stale_minutes=15):
    """Fail and requeue scans abandoned by a lost worker."""
    return {"recovered": recover_stale_scans(stale_minutes=stale_minutes)}
