from datetime import timedelta

from celery import shared_task
from django.db import transaction
from django.utils import timezone

from apps.intake.models import ArtifactScanOutboxEvent
from apps.intake.management.commands.scan_quarantine import (
    process_artifact,
    recover_stale_scans,
)

OUTBOX_MAX_ATTEMPTS = 12
OUTBOX_BASE_DELAY_SECONDS = 15
OUTBOX_MAX_DELAY_SECONDS = 15 * 60


@shared_task(
    name="sdix.intake.scan_artifact",
    acks_late=True,
)
def scan_quarantine_artifact_task(artifact_id):
    """Scan one quarantined artifact; the state lock makes delivery idempotent."""
    return process_artifact(artifact_id)


@shared_task(name="sdix.intake.dispatch_scan_outbox")
def dispatch_quarantine_scan_outbox_task(batch_size=100):
    """Publish durable malware-scan requests with bounded broker retry."""
    now = timezone.now()
    event_ids = list(
        ArtifactScanOutboxEvent.objects.filter(
            status=ArtifactScanOutboxEvent.Status.PENDING,
            next_attempt_at__lte=now,
        )
        .order_by("created_at")
        .values_list("id", flat=True)[:batch_size]
    )
    published = retried = dead = 0

    for event_id in event_ids:
        with transaction.atomic():
            event = (
                ArtifactScanOutboxEvent.objects.select_for_update()
                .filter(
                    pk=event_id,
                    status=ArtifactScanOutboxEvent.Status.PENDING,
                    next_attempt_at__lte=timezone.now(),
                )
                .select_related("artifact")
                .first()
            )
            if event is None:
                continue

            try:
                scan_quarantine_artifact_task.apply_async(
                    args=[str(event.artifact_id)],
                    queue="scanning",
                    task_id=f"artifact-scan-outbox-{event.pk}",
                )
            except Exception as exc:
                event.attempts += 1
                event.last_error = (
                    str(exc)[:240]
                    if isinstance(exc, (ValueError, KeyError))
                    else "broker_dispatch_failed"
                )
                if event.attempts >= OUTBOX_MAX_ATTEMPTS:
                    event.status = ArtifactScanOutboxEvent.Status.DEAD
                    dead += 1
                else:
                    delay = min(
                        OUTBOX_BASE_DELAY_SECONDS * (2 ** (event.attempts - 1)),
                        OUTBOX_MAX_DELAY_SECONDS,
                    )
                    event.next_attempt_at = timezone.now() + timedelta(seconds=delay)
                    retried += 1
                event.save(update_fields=[
                    "attempts", "last_error", "status", "next_attempt_at"
                ])
            else:
                event.status = ArtifactScanOutboxEvent.Status.PUBLISHED
                event.published_at = timezone.now()
                event.last_error = ""
                event.save(update_fields=["status", "published_at", "last_error"])
                published += 1

    return {"published": published, "retried": retried, "dead": dead}


@shared_task(name="sdix.intake.recover_stale_scans")
def recover_stale_quarantine_scans_task(stale_minutes=15):
    """Fail and requeue scans abandoned by a lost worker."""
    return {"recovered": recover_stale_scans(stale_minutes=stale_minutes)}
