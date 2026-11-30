import uuid
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class ArtifactReview(models.Model):
    class Status(models.TextChoices):
        BLOCKED = "blocked", "Blocked"
        REVIEW_PENDING = "review_pending", "Review pending"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey("organizations.Organization", on_delete=models.PROTECT, related_name="artifact_reviews")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="artifact_reviews_created")
    quarantine_reference = models.CharField(max_length=500)
    manifest_sha256 = models.CharField(max_length=64, db_index=True)
    manifest_snapshot = models.JSONField()
    inspection_report = models.JSONField(default=dict)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.BLOCKED, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [models.UniqueConstraint(fields=["organization", "manifest_sha256"], name="artifact_review_org_manifest_unique")]
        indexes = [models.Index(fields=["organization", "status", "created_at"], name="artrev_org_status_created_idx")]

    def clean(self):
        if len(self.manifest_sha256) != 64 or any(c not in "0123456789abcdef" for c in self.manifest_sha256.lower()):
            raise ValidationError({"manifest_sha256": "Expected SHA-256 digest."})
        if not isinstance(self.manifest_snapshot, dict) or not isinstance(self.inspection_report, dict):
            raise ValidationError("Manifest and report must be JSON objects.")
        if self.status == self.Status.APPROVED and self.inspection_report.get("approval_allowed") is not True:
            raise ValidationError("Approval requires passing gate report.")

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("Review records are immutable; use the review service.")
        self.full_clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Artifact review records cannot be deleted.")


class ArtifactReviewFile(models.Model):
    """Immutable metadata binding one quarantined file to its review manifest."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    review = models.ForeignKey(ArtifactReview, on_delete=models.PROTECT, related_name="files")
    artifact = models.OneToOneField("intake.Artifact", null=True, blank=True, on_delete=models.PROTECT, related_name="review_file")
    relative_path = models.CharField(max_length=1024)
    extension = models.CharField(max_length=16)
    size_bytes = models.PositiveBigIntegerField()
    sha256 = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["relative_path"]
        constraints = [
            models.UniqueConstraint(fields=["review", "relative_path"], name="arfile_review_path_unique"),
        ]
        indexes = [models.Index(fields=["review", "created_at"], name="arfile_review_created_idx")]

    def clean(self):
        from pathlib import PurePosixPath
        path = self.relative_path
        parsed = PurePosixPath(path)
        if (not path or "\\" in path or parsed.is_absolute()
                or any(part in {"", ".", ".."} for part in path.split("/"))):
            raise ValidationError({"relative_path": "Expected a safe relative POSIX path."})
        if len(self.sha256) != 64 or any(c not in "0123456789abcdef" for c in self.sha256.lower()):
            raise ValidationError({"sha256": "Expected SHA-256 digest."})
        if self.size_bytes < 1:
            raise ValidationError({"size_bytes": "File size must be positive."})

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("Quarantined file records are immutable.")
        self.full_clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Quarantined file records cannot be deleted.")


class ArtifactReviewEvent(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    review = models.ForeignKey(ArtifactReview, on_delete=models.PROTECT, related_name="events")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="artifact_review_events")
    event_type = models.CharField(max_length=40)
    from_status = models.CharField(max_length=20, blank=True)
    to_status = models.CharField(max_length=20)
    reason = models.TextField()
    manifest_sha256 = models.CharField(max_length=64)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["created_at"]
        indexes = [models.Index(fields=["review", "created_at"], name="arrev_evt_review_created")]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("Review events are append-only.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Review events cannot be deleted.")


class ArtifactPromotion(models.Model):
    """Durable, tenant-bound request to copy an approved artifact privately."""

    class DestinationType(models.TextChoices):
        PROJECT = "project", "Research project"
        DATASET = "dataset", "Dataset"

    class Status(models.TextChoices):
        REQUESTED = "requested", "Requested"
        COPYING = "copying", "Copying"
        STORAGE_VERIFIED = "storage_verified", "Storage verified"
        REGISTERED_PRIVATE = "registered_private", "Registered privately"
        FAILED = "failed", "Failed"
        INTEGRITY_FAILED = "integrity_failed", "Integrity failed"
        CANCELLED = "cancelled", "Cancelled"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        "organizations.Organization", on_delete=models.PROTECT,
        related_name="artifact_promotions",
    )
    review = models.ForeignKey(
        ArtifactReview, on_delete=models.PROTECT, related_name="promotions",
    )
    requester = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        related_name="artifact_promotions_requested",
    )
    destination_type = models.CharField(max_length=16, choices=DestinationType.choices)
    destination_id = models.UUIDField()
    idempotency_key = models.CharField(max_length=128)
    manifest_sha256 = models.CharField(max_length=64)
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.REQUESTED)
    failure_code = models.CharField(max_length=64, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "idempotency_key"],
                name="prom_org_idempotency_unique",
            ),
        ]
        indexes = [
            models.Index(fields=["organization", "status", "created_at"], name="prom_org_status_created_idx"),
            models.Index(fields=["review", "destination_type", "destination_id"], name="prom_review_dest_idx"),
        ]

    def clean(self):
        if self.review_id and self.organization_id != self.review.organization_id:
            raise ValidationError("Promotion organization must match its review.")
        if self.manifest_sha256 != (self.review.manifest_sha256 if self.review_id else None):
            raise ValidationError("Promotion digest must match the persisted review.")
        if len(self.manifest_sha256) != 64 or any(
            c not in "0123456789abcdef" for c in self.manifest_sha256.lower()
        ):
            raise ValidationError({"manifest_sha256": "Expected SHA-256 digest."})
        if not self.idempotency_key or len(self.idempotency_key.strip()) != len(self.idempotency_key):
            raise ValidationError({"idempotency_key": "A nonblank, trimmed idempotency key is required."})

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("Promotion records are service-managed.")
        self.full_clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Promotion records cannot be deleted.")


class ArtifactPromotionEvent(models.Model):
    """Append-only history for promotion lifecycle and operator actions."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    promotion = models.ForeignKey(
        ArtifactPromotion, on_delete=models.PROTECT, related_name="events",
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        related_name="artifact_promotion_events",
    )
    event_type = models.CharField(max_length=40)
    from_status = models.CharField(max_length=24, blank=True)
    to_status = models.CharField(max_length=24)
    reason = models.CharField(max_length=1000, blank=True)
    manifest_sha256 = models.CharField(max_length=64)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["created_at"]
        indexes = [
            models.Index(fields=["promotion", "created_at"], name="prom_event_created_idx"),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("Promotion events are append-only.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Promotion events cannot be deleted.")
