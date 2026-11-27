import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils import timezone

from apps.organizations.models import Membership, Organization


class AccessGrant(models.Model):
    class Action(models.TextChoices):
        DATA_READ = "dataset.read", "Read data"
        DOWNLOAD = "dataset.download", "Download data"
        TRAIN = "model.train", "Train model"
        FINE_TUNE = "model.fine_tune", "Fine-tune model"
        EVALUATE = "model.evaluate", "Evaluate model"
        INFERENCE = "model.inference", "Inference"
        PUBLISH = "dataset.publish", "Publish data"
        REDISTRIBUTE = "dataset.redistribute", "Redistribute data"
        EXTERNAL_SHARE = "dataset.external_share", "Share externally"
        TRANSFORM = "dataset.transform", "Transform data"

    class Purpose(models.TextChoices):
        QUALITY = "internal_quality_review", "Internal quality review"
        RESEARCH = "research_analysis", "Research analysis"
        TRAINING = "model_training", "Model training"
        EVALUATION = "model_evaluation", "Model evaluation"
        SERVICE = "commercial_service", "Commercial service"
        PUBLICATION = "publication", "Publication"
        REDISTRIBUTION = "redistribution", "Redistribution"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT, related_name="access_grants")
    dataset = models.ForeignKey("datasets.Dataset", on_delete=models.PROTECT, related_name="access_grants")
    dataset_version = models.ForeignKey("datasets.DatasetVersion", on_delete=models.PROTECT, null=True, blank=True, related_name="access_grants")
    subject_user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="sdix_grants_received")
    subject_organization = models.ForeignKey(Organization, on_delete=models.PROTECT, null=True, blank=True, related_name="sdix_grants_received")
    action = models.CharField(max_length=32, choices=Action.choices)
    purpose = models.CharField(max_length=32, choices=Purpose.choices)
    basis = models.TextField(max_length=2000)
    evidence_item = models.ForeignKey("evidence.EvidenceItem", on_delete=models.PROTECT, null=True, blank=True, related_name="access_grants")
    grantor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="sdix_grants_issued")
    starts_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(subject_user__isnull=False, subject_organization__isnull=True)
                    | Q(subject_user__isnull=True, subject_organization__isnull=False)
                ),
                name="grant_exactly_one_subject",
            ),
            models.CheckConstraint(
                condition=Q(expires_at__isnull=True) | Q(expires_at__gt=models.F("starts_at")),
                name="grant_expiry_after_start",
            ),
        ]
        indexes = [models.Index(fields=["organization", "dataset", "action", "purpose"], name="grant_scope_idx")]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("Grant scope is immutable; use grant lifecycle events.")
        if self.dataset.organization_id != self.organization_id:
            raise ValidationError("Grant dataset must belong to its organisation.")
        if self.dataset_version and self.dataset_version.dataset_id != self.dataset_id:
            raise ValidationError("Grant version must belong to its dataset.")
        if self.subject_user_id and not self.subject_user.is_active:
            raise ValidationError("Inactive users cannot receive grants.")
        if self.subject_organization_id and self.subject_organization_id == self.organization_id:
            raise ValidationError("A tenant cannot grant itself rights through a subject-organisation grant.")
        if self.evidence_item_id and self.evidence_item.organization_id != self.organization_id:
            raise ValidationError("Grant evidence must belong to the grant organisation.")
        if not Membership.objects.filter(
            organization=self.organization,
            user_id=self.grantor_id,
            is_active=True,
            role__in=[Membership.Role.OWNER, Membership.Role.ADMIN],
        ).exists():
            raise ValidationError("Grantor must be an active owner or admin.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Grants are retained; revoke them through lifecycle events.")

    @property
    def lifecycle_status(self):
        prefetched_events = getattr(self, "_prefetched_objects_cache", {}).get("events")
        if prefetched_events is not None:
            latest = prefetched_events[0] if prefetched_events else None
        else:
            latest = self.events.order_by("-created_at", "-id").first()

        if not latest:
            return "pending"
        if latest.event_type != "approved":
            return latest.event_type

        now = timezone.now()
        if self.starts_at > now:
            return "scheduled"
        if self.expires_at and self.expires_at <= now:
            return "expired"
        return "active"


class GrantEvent(models.Model):
    class EventType(models.TextChoices):
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"
        REVOKED = "revoked", "Revoked"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    grant = models.ForeignKey(AccessGrant, on_delete=models.PROTECT, related_name="events")
    event_type = models.CharField(max_length=16, choices=EventType.choices)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="sdix_grant_events")
    reason = models.TextField(max_length=2000)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("Grant lifecycle events are append-only.")
        latest = self.grant.events.order_by("-created_at", "-id").first()
        prior = latest.event_type if latest else "pending"
        allowed = {"pending": {"approved", "rejected"}, "approved": {"revoked"}, "rejected": set(), "revoked": set()}
        if self.event_type not in allowed.get(prior, set()):
            raise ValidationError("Invalid grant lifecycle transition.")
        member = Membership.objects.filter(
            organization=self.grant.organization,
            user=self.actor,
            is_active=True,
            role__in=[Membership.Role.OWNER, Membership.Role.ADMIN],
        ).first()
        if not member:
            raise ValidationError("Only an active owner/admin may change grant lifecycle.")
        if self.event_type in {"approved", "rejected"} and self.actor_id == self.grant.grantor_id:
            raise ValidationError("Grantors cannot approve or reject their own grants.")
        if self.event_type == "approved" and not self.grant.evidence_item_id:
            raise ValidationError("Grants require linked evidence before approval.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Grant lifecycle history is append-only.")


class PolicyDecision(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT, related_name="policy_decisions")
    subject = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="sdix_policy_decisions")
    dataset = models.ForeignKey("datasets.Dataset", on_delete=models.PROTECT, related_name="policy_decisions")
    dataset_version = models.ForeignKey("datasets.DatasetVersion", on_delete=models.PROTECT, null=True, blank=True, related_name="policy_decisions")
    action = models.CharField(max_length=32)
    purpose = models.CharField(max_length=32)
    allowed = models.BooleanField()
    reason_code = models.CharField(max_length=64)
    explanation = models.CharField(max_length=500, blank=True)
    policy_version = models.CharField(max_length=32, default="sdix-policy-0.2")
    matched_grant = models.ForeignKey(AccessGrant, on_delete=models.PROTECT, null=True, blank=True, related_name="decisions")
    correlation_id = models.CharField(max_length=128, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["organization", "created_at"], name="policy_org_created_idx"),
            models.Index(fields=["dataset", "action", "purpose"], name="policy_eval_idx"),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("Policy decisions are append-only.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Policy decisions are append-only.")
