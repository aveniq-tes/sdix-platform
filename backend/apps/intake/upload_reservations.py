"""Recovery for durable, database-first private upload reservations."""

import logging
import uuid

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.audit.services import record_event

from .integrity import verify_artifact_content
from .models import Artifact, ArtifactScanOutboxEvent
from .scan_policy import UPLOAD_RECOVERY_LEASE

logger = logging.getLogger(__name__)

MAX_UPLOAD_RECOVERY_BATCH = 500


def recover_stale_upload_reservations(*, batch_size=100, now=None):
    """Recover expired upload reservations without deleting stored objects.

    A reservation is claimed with a fresh fencing token before storage I/O.
    Valid objects are moved into quarantine and receive a scan-outbox event.
    Missing or invalid objects become FAILED and remain referenced by their
    Artifact row for governed review. Transient storage failures are deferred.
    """
    batch_size = max(1, min(int(batch_size), MAX_UPLOAD_RECOVERY_BATCH))
    now = now or timezone.now()

    artifact_ids = list(
        Artifact.objects.filter(
            state=Artifact.State.UPLOADING,
            upload_lease_expires_at__lte=now,
        )
        .order_by("upload_lease_expires_at", "created_at")
        .values_list("pk", flat=True)[:batch_size]
    )

    result = {
        "checked": 0,
        "recovered": 0,
        "failed": 0,
        "deferred": 0,
        "skipped": 0,
        "errors": 0,
    }

    for artifact_id in artifact_ids:
        recovery_token = uuid.uuid4()

        # Claim the expired reservation in a short transaction. Replacing its
        # token fences off the original request and any competing recovery task.
        with transaction.atomic():
            artifact = (
                Artifact.objects.select_for_update()
                .select_related("dataset_version")
                .filter(
                    pk=artifact_id,
                    state=Artifact.State.UPLOADING,
                    upload_lease_expires_at__lte=now,
                )
                .first()
            )
            if artifact is None:
                result["skipped"] += 1
                continue

            artifact.upload_token = recovery_token
            artifact.upload_lease_expires_at = timezone.now() + UPLOAD_RECOVERY_LEASE
            artifact.save(
                update_fields=[
                    "upload_token",
                    "upload_lease_expires_at",
                    "updated_at",
                ]
            )
            storage_key = artifact.file.name
            probe_started_at = artifact.scan_details.get("upload_recovery_probe_at")
            if not probe_started_at:
                # An expired lease alone cannot prove that the original storage
                # writer has stopped. Fence its database finalization, then allow
                # a settling window before inspecting an object that may still be
                # in the process of being written.
                artifact.scan_details = {
                    **artifact.scan_details,
                    "upload_recovery_probe_at": timezone.now().isoformat(),
                }
                artifact.save(
                    update_fields=["scan_details", "updated_at"]
                )
                result["deferred"] += 1
                continue

        result["checked"] += 1

        # Never hold a database row lock while making remote object-storage calls.
        try:
            if not storage_key:
                verified, reason = False, "storage_identity_missing"
            elif not artifact.file.storage.exists(storage_key):
                verified, reason = False, "object_missing"
            else:
                verified, reason, _digest, _size = verify_artifact_content(
                    artifact,
                    expected_version=artifact.dataset_version,
                    max_bytes=settings.SDIX_MAX_UPLOAD_BYTES,
                )
        except Exception:
            logger.exception(
                "Could not inspect expired private upload reservation %s",
                artifact_id,
            )
            verified, reason = False, "storage_unavailable"

        with transaction.atomic():
            current = (
                Artifact.objects.select_for_update()
                .select_related("dataset_version__dataset")
                .filter(
                    pk=artifact_id,
                    state=Artifact.State.UPLOADING,
                    upload_token=recovery_token,
                )
                .first()
            )
            if current is None:
                result["skipped"] += 1
                continue

            if reason == "storage_unavailable":
                current.upload_lease_expires_at = (
                    timezone.now() + UPLOAD_RECOVERY_LEASE
                )
                current.scan_details = {
                    "error_type": "upload_recovery_storage_unavailable"
                }
                current.save(
                    update_fields=[
                        "upload_lease_expires_at",
                        "scan_details",
                        "updated_at",
                    ]
                )
                result["deferred"] += 1
                continue

            if verified:
                current.state = Artifact.State.QUARANTINED
                current.upload_token = None
                current.upload_lease_expires_at = None
                current.scan_details = {"upload_recovery": "completed"}
                current.save(
                    update_fields=[
                        "state",
                        "upload_token",
                        "upload_lease_expires_at",
                        "scan_details",
                        "updated_at",
                    ]
                )
                ArtifactScanOutboxEvent.objects.get_or_create(artifact=current)
                record_event(
                    organization=current.dataset_version.dataset.organization,
                    actor=None,
                    event_type="dataset.artifact.quarantined",
                    target_type="artifact",
                    target_id=current.pk,
                    metadata={
                        "status": Artifact.State.QUARANTINED,
                        "reason": "stale_upload_recovered",
                    },
                )
                result["recovered"] += 1
                continue

            current.state = Artifact.State.FAILED
            current.upload_token = None
            current.upload_lease_expires_at = None
            current.scan_details = {
                "error_type": "upload_recovery_failed",
                "reason": reason,
            }
            current.save(
                update_fields=[
                    "state",
                    "upload_token",
                    "upload_lease_expires_at",
                    "scan_details",
                    "updated_at",
                ]
            )
            record_event(
                organization=current.dataset_version.dataset.organization,
                actor=None,
                event_type="dataset.artifact.upload_failed",
                target_type="artifact",
                target_id=current.pk,
                metadata={
                    "status": Artifact.State.FAILED,
                    "reason": reason,
                },
            )
            result["failed"] += 1

    return result
