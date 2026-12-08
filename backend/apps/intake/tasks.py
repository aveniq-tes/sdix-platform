import uuid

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
from apps.intake.scan_policy import (
    BROKER_MAX_ATTEMPTS,
    PUBLISHED_START_LEASE,
    RETRY_BASE_DELAY_SECONDS,
    RETRY_MAX_DELAY_SECONDS,
)


def _retry_delay(attempt):
    return min(
        RETRY_BASE_DELAY_SECONDS * (2 ** max(0, attempt - 1)),
        RETRY_MAX_DELAY_SECONDS,
    )


@shared_task(
    name="sdix.intake.scan_artifact",
    acks_late=True,
)
def scan_quarantine_artifact_task(artifact_id, event_id=None, lease_token=None):
    """Scan only the delivery generation that currently owns the artifact lease."""
    if not event_id or not lease_token:
        return None
    return process_artifact(
        artifact_id, event_id=event_id, lease_token=lease_token
    )


@shared_task(name="sdix.intake.dispatch_scan_outbox")
def dispatch_quarantine_scan_outbox_task(batch_size=100):
    """Reserve, publish and lease durable malware-scan requests."""
    batch_size = max(1, min(int(batch_size), 1000))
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
            # Lock only the outbox row. Paths that need both rows lock
            # event first, then artifact.
            event = (
                ArtifactScanOutboxEvent.objects.select_for_update()
                .filter(
                    pk=event_id,
                    status=ArtifactScanOutboxEvent.Status.PENDING,
                    next_attempt_at__lte=timezone.now(),
                )
                .first()
            )
            if event is None:
                continue

            delivery_token = uuid.uuid4()
            reserved_at = timezone.now()
            event.status = ArtifactScanOutboxEvent.Status.PUBLISHED
            event.published_at = reserved_at
            event.lease_token = delivery_token
            event.lease_expires_at = reserved_at + PUBLISHED_START_LEASE
            event.worker_started_at = None
            event.last_error = ""
            event.save(
                update_fields=[
                    "status",
                    "published_at",
                    "lease_token",
                    "lease_expires_at",
                    "worker_started_at",
                    "last_error",
                ]
            )
            artifact_id = event.artifact_id
            task_id = f"artifact-scan-outbox-{event.pk}-{delivery_token.hex}"

        try:
            scan_quarantine_artifact_task.apply_async(
                args=[str(artifact_id), str(event_id), str(delivery_token)],
                queue="scanning",
                task_id=task_id,
            )
        except Exception:
            with transaction.atomic():
                event = (
                    ArtifactScanOutboxEvent.objects.select_for_update()
                    .filter(
                        pk=event_id,
                        status=ArtifactScanOutboxEvent.Status.PUBLISHED,
                        lease_token=delivery_token,
                        worker_started_at__isnull=True,
                    )
                    .first()
                )
                if event is None:
                    continue

                event.attempts += 1
                event.last_error = "broker_dispatch_failed"
                event.lease_token = None
                event.lease_expires_at = None
                event.worker_started_at = None
                if event.attempts >= BROKER_MAX_ATTEMPTS:
                    event.status = ArtifactScanOutboxEvent.Status.DEAD
                    dead += 1
                else:
                    event.status = ArtifactScanOutboxEvent.Status.PENDING
                    event.next_attempt_at = timezone.now() + timedelta(
                        seconds=_retry_delay(event.attempts)
                    )
                    retried += 1
                event.save(
                    update_fields=[
                        "attempts",
                        "last_error",
                        "lease_token",
                        "lease_expires_at",
                        "worker_started_at",
                        "status",
                        "next_attempt_at",
                    ]
                )
                if event.status == ArtifactScanOutboxEvent.Status.DEAD:
                    artifact = event.artifact
                    record_event(
                        organization=artifact.dataset_version.dataset.organization,
                        actor=None,
                        event_type="artifact.scan.dead_lettered",
                        target_type="artifact",
                        target_id=artifact.pk,
                        metadata={
                            "reason": "broker_dispatch_failed",
                            "broker_attempts": event.attempts,
                        },
                    )
        else:
            published += 1

    return {"published": published, "retried": retried, "dead": dead}


@shared_task(name="sdix.intake.recover_stale_scans")
def recover_stale_quarantine_scans_task(stale_minutes=15):
    """Fail and requeue scans abandoned by a lost worker."""
    return {"recovered": recover_stale_scans(stale_minutes=stale_minutes)}


@shared_task(name="sdix.intake.recover_upload_reservations")
def recover_stale_intake_upload_reservations_task(batch_size=100):
    """Recover uploads whose durable storage reservation lease has expired."""
    from .upload_reservations import recover_stale_upload_reservations

    return recover_stale_upload_reservations(batch_size=batch_size)


@shared_task(name="sdix.intake.reconcile_orphaned_artifacts")
def reconcile_orphaned_intake_artifacts_task(batch_size=100):
    """Report or remove aged unreferenced intake objects under the safety gate."""
    from django.conf import settings
    from .services import reconcile_orphaned_artifacts

    enabled = settings.SDIX_INTAKE_ORPHAN_CLEANUP_ENABLED
    result = reconcile_orphaned_artifacts(
        older_than=timedelta(hours=settings.SDIX_INTAKE_ORPHAN_GRACE_HOURS),
        limit=batch_size,
        dry_run=not enabled,
    )
    result["cleanup_enabled"] = enabled
    return result
