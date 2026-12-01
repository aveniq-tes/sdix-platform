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


def _apply_dispatch_failure(event, exc):
    """Persist retry state and audit while the caller holds the event row lock."""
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
        event.status = ArtifactScanOutboxEvent.Status.PENDING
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


def _record_dispatch_failure(event_id, exc):
    """Testable failure transition for a claimed or legacy pending event."""
    with transaction.atomic():
        event = (
            ArtifactScanOutboxEvent.objects.select_for_update()
            .select_related("artifact__dataset_version__dataset")
            .filter(
                pk=event_id,
                status__in=[
                    ArtifactScanOutboxEvent.Status.DISPATCHING,
                    ArtifactScanOutboxEvent.Status.PENDING,
                ],
            )
            .first()
        )
        if event is None:
            return "ignored"
        return _apply_dispatch_failure(event, exc)


def _publish_scan_event(event_id, artifact_id):
    """Publish a committed outbox event while holding its dispatch reservation.

    The reservation is created in the original upload/retry transaction and
    committed before this callback runs. The row lock here prevents another
    callback or retry from invalidating the reservation between validation,
    broker acceptance, and the PUBLISHED transition.
    """
    with transaction.atomic():
        event = (
            ArtifactScanOutboxEvent.objects.select_for_update()
            .select_related("artifact__dataset_version__dataset")
            .filter(pk=event_id, status=ArtifactScanOutboxEvent.Status.DISPATCHING)
            .first()
        )
        if event is None:
            return "ignored"

        try:
            scan_quarantine_artifact_task.apply_async(
                args=[str(artifact_id)],
                queue="scanning",
                task_id=f"artifact-scan-outbox-{event_id}",
            )
        except Exception as exc:
            return _apply_dispatch_failure(event, exc)

        event.status = ArtifactScanOutboxEvent.Status.PUBLISHED
        event.dispatching_at = None
        event.published_at = timezone.now()
        event.last_error = ""
        event.save(
            update_fields=["status", "dispatching_at", "published_at", "last_error"]
        )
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
    """Reserve due scan events, then publish after the reservation commits."""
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

            # Persist the reservation before releasing the row lock. Competing
            # dispatchers then observe DISPATCHING rather than PENDING.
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
    """Fail abandoned scans and reclaim expired outbox dispatch reservations."""
    return {"recovered": recover_stale_scans(stale_minutes=stale_minutes)}
