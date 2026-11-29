import uuid
from pathlib import Path

from django.core.exceptions import ValidationError
from django.db import models

from .storage import quarantine_storage


def artifact_upload_to(instance, filename):
    """Build a server-controlled, tenant-scoped object key.

    The supplied basename is intentionally discarded. Only a validated,
    allowlisted extension is retained for operational convenience.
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
        QUARANTINED = "quarantined", "Quarantined"
        SCANNING = "scanning", "Scanning"
        CLEAN = "clean", "Clean"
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
            )
        ]

    def save(self, *args, **kwargs):
        previous_state = None
        if not self._state.adding:
            previous_state = (
                type(self).objects.filter(pk=self.pk)
                .values_list("state", flat=True)
                .first()
            )
        if previous_state is not None and self.state != previous_state:
            transitions = {
                self.State.QUARANTINED: {
                    self.State.SCANNING, self.State.REJECTED, self.State.FAILED
                },
                self.State.SCANNING: {
                    self.State.CLEAN, self.State.REJECTED, self.State.FAILED
                },
                self.State.FAILED: {self.State.SCANNING, self.State.REJECTED},
                self.State.CLEAN: {self.State.REJECTED},
                self.State.REJECTED: set(),
            }
            if self.state not in transitions.get(previous_state, set()):
                raise ValidationError("Invalid artifact state transition.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError(
            "Artifacts are retained; deletion requires a governed retention workflow."
        )

    def __str__(self):
        return f"{self.detected_format} artifact {self.id} ({self.state})"
