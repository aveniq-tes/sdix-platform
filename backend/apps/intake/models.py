import uuid
from pathlib import Path

from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from .storage import quarantine_storage


def artifact_upload_to(instance, filename):
    """Build a server-controlled, tenant-scoped object key.

    The supplied basename is discarded. Only a validated extension is retained.
    """
    suffix = Path(filename).suffix.lower()
    if suffix not in {".csv", ".json", ".txt"}:
        raise ValidationError("Unsupported artifact storage extension.")

    organization_id = instance.dataset_version.dataset.organization_id
    dataset_id = instance.dataset_version.dataset_id
    version_id = instance.dataset_version_id
    return (
        f"organizations/{organization_id}/datasets/{dataset_id}/"
        f"versions/{version_id}/{instance.pk.hex}{suffix}"
    )


class Artifact(models.Model):
    class State(models.TextChoices):
        UPLOADING = "uploading", "Upload reserved"
        QUARANTINED = "quarantined", "Quarantined"
        SCANNING = "scanning", "Scanning"
        CLEAN = "clean", "Scanner cleared"
        APPROVED = "approved", "Human approved"
        REJECTED = "rejected", "Rejected"
        FAILED = "failed", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    dataset_version = models.ForeignKey(
        "datasets.DatasetVersion",
        on_delete=models.PROTECT,
        related_name="artifacts",
    )
    file = models.FileField(
        storage=quarantine_storage,
        upload_to=artifact_upload_to,
        max_length=512,
    )
    upload_token = models.UUIDField(null=True, blank=True, editable=False)
    upload_lease_expires_at = models.DateTimeField(null=True, blank=True, editable=False)
    original_filename = models.CharField(max_length=255)
    detected_format = models.CharField(max_length=16)
    checksum_sha256 = models.CharField(max_length=64)
    byte_size = models.PositiveBigIntegerField()
    state = models.CharField(
        max_length=16, choices=State.choices, default=State.QUARANTINED
    )
    scanner_name = models.CharField(max_length=80, blank=True)
    scanner_version = models.CharField(max_length=80, blank=True)
    scan_details = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(
                fields=["state", "created_at"],
                name="intake_state_created_idx",
            ),
            models.Index(
                fields=["state", "upload_lease_expires_at"],
                name="intake_upload_lease_idx",
            ),
        ]

    def save(self, *args, **kwargs):
        if self._state.adding and self.state not in {
            self.State.QUARANTINED,
            self.State.UPLOADING,
        }:
            raise ValidationError(
                "New artifacts must enter private upload reservation or quarantine first."
            )

        if self.state == self.State.UPLOADING and (
            not self.file.name
            or self.upload_token is None
            or self.upload_lease_expires_at is None
        ):
            raise ValidationError(
                "Upload reservations require a storage key, fencing token, and lease."
            )

        previous_state = None
        if not self._state.adding:
            previous_state = (
                type(self).objects.filter(pk=self.pk)
                .values_list("state", flat=True)
                .first()
            )

        if previous_state is not None and self.state != previous_state:
            transitions = {
                self.State.UPLOADING: {self.State.QUARANTINED, self.State.FAILED},
                self.State.QUARANTINED: {
                    self.State.SCANNING, self.State.REJECTED, self.State.FAILED
                },
                self.State.SCANNING: {
                    self.State.CLEAN, self.State.REJECTED, self.State.FAILED
                },
                self.State.FAILED: {self.State.SCANNING, self.State.REJECTED},
                self.State.CLEAN: {self.State.APPROVED, self.State.REJECTED},
                self.State.APPROVED: {self.State.REJECTED},
                self.State.REJECTED: set(),
            }
            if self.state not in transitions.get(previous_state, set()):
                raise ValidationError("Invalid artifact state transition.")

            if self.state == self.State.CLEAN and (
                not self.scanner_name.strip()
                or not self.scanner_version.strip()
                or not isinstance(self.scan_details, dict)
                or self.scan_details.get("result") != "clean"
            ):
                raise ValidationError(
                    "Scanner clearance requires a recorded clean scanner result."
                )

        if not self._state.adding:
            previous = type(self).objects.filter(pk=self.pk).first()
            if previous is not None:
                immutable = [
                    "dataset_version_id",
                    "file",
                    "original_filename",
                    "detected_format",
                    "checksum_sha256",
                    "byte_size",
                ]
                if any(getattr(previous, field) != getattr(self, field) for field in immutable):
                    raise ValidationError("Artifact identity and verified content metadata are immutable.")

        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError(
            "Artifacts are retained; deletion requires a governed retention workflow."
        )

    def __str__(self):
        return f"{self.detected_format} artifact {self.id} ({self.state})"



class ArtifactScanOutboxEvent(models.Model):
    """Durable request to scan one quarantined artifact."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        PUBLISHED = "published", "Published"
        COMPLETED = "completed", "Completed"
        DEAD = "dead", "Dead letter"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    artifact = models.OneToOneField(
        Artifact,
        on_delete=models.PROTECT,
        related_name="scan_outbox_event",
    )
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.PENDING,
    )
    attempts = models.PositiveSmallIntegerField(default=0)
    worker_attempts = models.PositiveSmallIntegerField(default=0)
    delivery_attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(default=timezone.now)
    published_at = models.DateTimeField(null=True, blank=True)
    worker_started_at = models.DateTimeField(null=True, blank=True)
    lease_expires_at = models.DateTimeField(null=True, blank=True)
    lease_token = models.UUIDField(null=True, blank=True)
    last_error = models.CharField(max_length=240, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]
        indexes = [
            models.Index(
                fields=["status", "next_attempt_at", "created_at"],
                name="intake_scan_outbox_due_idx",
            ),
            models.Index(
                fields=["status", "lease_expires_at"],
                name="intake_scan_lease_due_idx",
            ),
        ]
