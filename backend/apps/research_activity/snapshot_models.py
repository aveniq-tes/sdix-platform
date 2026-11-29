import hashlib
import json
import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class ReproducibilitySnapshot(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey("projects.ResearchProject", on_delete=models.PROTECT, related_name="reproducibility_snapshots")
    sequence = models.PositiveIntegerField()
    manifest = models.JSONField()
    manifest_sha256 = models.CharField(max_length=64)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="sdix_reproducibility_snapshots")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-sequence"]
        constraints = [
            models.UniqueConstraint(fields=["project", "sequence"], name="research_snapshot_project_sequence_uniq"),
            models.CheckConstraint(condition=models.Q(sequence__gte=1), name="research_snapshot_sequence_positive"),
        ]

    @staticmethod
    def digest_manifest(manifest):
        payload = json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("Reproducibility snapshots are immutable.")
        if not isinstance(self.manifest, dict):
            raise ValidationError("Snapshot manifest must be a JSON object.")
        if self.manifest_sha256 != self.digest_manifest(self.manifest):
            raise ValidationError("Snapshot checksum does not match its manifest.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Reproducibility snapshots are retained.")
