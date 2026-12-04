import uuid
import json
import hashlib

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q
from django.db.models.signals import pre_save
from django.utils import timezone

from apps.organizations.models import Membership, Organization
from .locking import acquire_grant_scope_lock


def _require_grant_persistence_authorization(capability, *, model, instance, service_name):
    from .services import _consume_grant_persistence_authorization

    if not _consume_grant_persistence_authorization(
        capability,
        model=model,
        instance=instance,
        operation=service_name,
    ):
        raise ValidationError(
            f"Use the audited apps.policy.services.{service_name}() operation "
            "to persist grant records."
        )


class GrantLifecycleQuerySet(models.QuerySet):
    """Reject ORM bulk writes that bypass grant validation and scope locking.

    Grant creation and lifecycle events are intentionally served by
    ``apps.policy.services.create_grant`` and
    ``apps.policy.services.change_grant_lifecycle``.  ``QuerySet.update`` and
    the bulk helpers would skip ``Model.save`` entirely, so they are refused
    here rather than silently bypassing validation, audit and serialization.
    Instance creation also requires an opaque, one-use persistence capability
    passed by the audited service. Raw fixture persistence is rejected by the
    grant models' ``save_base`` overrides and ``pre_save`` receivers. Direct
    SQL and external database writers remain outside this application-level
    guard; see ``apps.policy.locking`` for the equivalent direct-SQL limitation.
    """

    def update(self, **kwargs):
        raise ValidationError(
            "Direct QuerySet.update() is not permitted for grant records; "
            "use the grant lifecycle service."
        )

    def bulk_create(self, objs, *args, **kwargs):
        raise ValidationError(
            "bulk_create() is not permitted for grant records; create grants "
            "through the grant lifecycle service."
        )

    def bulk_update(self, objs, fields, *args, **kwargs):
        raise ValidationError(
            "bulk_update() is not permitted for grant records; use the grant "
            "lifecycle service."
        )

    def delete(self):
        raise ValidationError(
            "Grant records cannot be deleted; revoke them through lifecycle events."
        )


class GrantLifecycleManager(models.Manager.from_queryset(GrantLifecycleQuerySet)):
    pass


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
        RESEARCH_EXECUTE = "research.execute", "Execute research"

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

    objects = GrantLifecycleManager()

    class Meta:
        base_manager_name = "objects"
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

    def save(self, *args, _policy_persistence_capability=None, **kwargs):
        if not self._state.adding:
            raise ValidationError("Grant scope is immutable; use grant lifecycle events.")
        with transaction.atomic():
            # Creation participates in the same serialized scope as evaluation
            # and lifecycle events.  A pending grant is not selectable yet, but
            # serializing creation keeps create+approve atomic with respect to
            # a concurrent evaluation.
            acquire_grant_scope_lock(
                organization_id=self.organization_id,
                dataset_id=self.dataset_id,
                action=self.action,
                purpose=self.purpose,
            )
            if self.dataset.organization_id != self.organization_id:
                raise ValidationError("Grant dataset must belong to its organisation.")
            if self.dataset_version and self.dataset_version.dataset_id != self.dataset_id:
                raise ValidationError("Grant version must belong to its dataset.")
            if self.subject_user_id and not self.subject_user.is_active:
                raise ValidationError("Inactive users cannot receive grants.")
            if self.subject_organization_id and self.subject_organization_id == self.organization_id:
                raise ValidationError("A tenant cannot grant itself rights through a subject-organisation grant.")
            if self.evidence_item_id:
                evidence = self.evidence_item
                if evidence.organization_id != self.organization_id:
                    raise ValidationError("Grant evidence must belong to the grant organisation.")
                if evidence.dataset_id and evidence.dataset_id != self.dataset_id:
                    raise ValidationError("Grant evidence must belong to the grant dataset.")
                if evidence.dataset_version_id and evidence.dataset_version_id != self.dataset_version_id:
                    raise ValidationError("Grant evidence version must match the grant version scope.")
            if not Membership.objects.filter(
                organization=self.organization,
                user_id=self.grantor_id,
                is_active=True,
                role__in=[Membership.Role.OWNER, Membership.Role.ADMIN],
            ).exists():
                raise ValidationError("Grantor must be an active owner or admin.")
            self._policy_persistence_capability = _policy_persistence_capability
            try:
                super().save(*args, **kwargs)
            finally:
                self.__dict__.pop("_policy_persistence_capability", None)

    def save_base(self, raw=False, *args, **kwargs):
        if raw:
            raise ValidationError("Raw fixture persistence is prohibited for policy grants.")
        capability = self.__dict__.pop("_policy_persistence_capability", None)
        _require_grant_persistence_authorization(
            capability,
            model=AccessGrant,
            instance=self,
            service_name="create_grant",
        )
        return super().save_base(raw=raw, *args, **kwargs)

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

    objects = GrantLifecycleManager()

    class Meta:
        base_manager_name = "objects"
        ordering = ["-created_at", "-id"]

    def save(self, *args, _policy_persistence_capability=None, **kwargs):
        if not self._state.adding:
            raise ValidationError("Grant lifecycle events are append-only.")
        with transaction.atomic():
            # Take the same scope lock as policy evaluation before touching the
            # grant row.  This prevents a newly approved/revoked grant from
            # changing the grant selection while a protected operation is
            # committing.  Grant scope fields are immutable, so reading them
            # before the lock is safe.
            scope = AccessGrant.objects.only(
                "organization_id", "dataset_id", "action", "purpose"
            ).get(pk=self.grant_id)
            acquire_grant_scope_lock(
                organization_id=scope.organization_id,
                dataset_id=scope.dataset_id,
                action=scope.action,
                purpose=scope.purpose,
            )
            grant = AccessGrant.objects.select_for_update().get(pk=self.grant_id)
            self.grant = grant
            latest = grant.events.order_by("-created_at", "-id").first()
            prior = latest.event_type if latest else "pending"
            allowed = {"pending": {"approved", "rejected"}, "approved": {"revoked"}, "rejected": set(), "revoked": set()}
            if self.event_type not in allowed.get(prior, set()):
                raise ValidationError("Invalid grant lifecycle transition.")
            member = Membership.objects.filter(
                organization=grant.organization,
                user=self.actor,
                is_active=True,
                role__in=[Membership.Role.OWNER, Membership.Role.ADMIN],
            ).first()
            if not member:
                raise ValidationError("Only an active owner/admin may change grant lifecycle.")
            if self.event_type in {"approved", "rejected"} and self.actor_id == grant.grantor_id:
                raise ValidationError("Grantors cannot approve or reject their own grants.")
            if self.event_type == "approved" and not grant.evidence_item_id:
                raise ValidationError("Grants require linked evidence before approval.")
            self._policy_persistence_capability = _policy_persistence_capability
            try:
                super().save(*args, **kwargs)
            finally:
                self.__dict__.pop("_policy_persistence_capability", None)

    def save_base(self, raw=False, *args, **kwargs):
        if raw:
            raise ValidationError("Raw fixture persistence is prohibited for grant events.")
        capability = self.__dict__.pop("_policy_persistence_capability", None)
        _require_grant_persistence_authorization(
            capability,
            model=GrantEvent,
            instance=self,
            service_name="change_grant_lifecycle",
        )
        return super().save_base(raw=raw, *args, **kwargs)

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


class PolicyChangeSimulation(models.Model):
 class Operation(models.TextChoices):
  GRANT="grant","Proposed grant"
  REVOKE="revoke","Simulated revoke"
 id=models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False)
 organization=models.ForeignKey(Organization,on_delete=models.PROTECT,related_name="policy_change_simulations")
 dataset=models.ForeignKey("datasets.Dataset",on_delete=models.PROTECT,related_name="policy_change_simulations")
 dataset_version=models.ForeignKey("datasets.DatasetVersion",on_delete=models.PROTECT,null=True,blank=True,related_name="policy_change_simulations")
 requested_by=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT,related_name="sdix_policy_change_simulations")
 subject_user=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT,null=True,blank=True,related_name="sdix_policy_change_subject")
 operation=models.CharField(max_length=12,choices=Operation.choices)
 target_grant=models.ForeignKey(AccessGrant,on_delete=models.PROTECT,null=True,blank=True,related_name="change_simulations")
 action=models.CharField(max_length=32)
 purpose=models.CharField(max_length=32)
 proposed_grant=models.JSONField(default=dict,blank=True)
 snapshot=models.JSONField()
 checksum_sha256=models.CharField(max_length=64)
 created_at=models.DateTimeField(auto_now_add=True)
 class Meta:
  ordering=["-created_at"]
  indexes=[models.Index(fields=["organization","created_at"],name="policychange_org_created_idx")]
 def save(self,*args,**kwargs):
  if not self._state.adding:raise ValidationError("Policy change simulations are immutable snapshots.")
  if self.dataset.organization_id!=self.organization_id:raise ValidationError("Dataset must belong to simulation organisation.")
  if self.dataset_version_id and self.dataset_version.dataset_id!=self.dataset_id:raise ValidationError("Version must belong to selected dataset.")
  if self.target_grant_id and (self.target_grant.organization_id!=self.organization_id or self.target_grant.dataset_id!=self.dataset_id):raise ValidationError("Target grant must belong to selected organisation and dataset.")
  canonical=json.dumps(self.snapshot,sort_keys=True,separators=(",",":"),ensure_ascii=False,default=str)
  digest=hashlib.sha256(canonical.encode()).hexdigest()
  if self.checksum_sha256 and self.checksum_sha256!=digest:raise ValidationError("Snapshot checksum mismatch.")
  self.checksum_sha256=digest
  super().save(*args,**kwargs)
 def delete(self,*args,**kwargs):raise ValidationError("Policy change simulations are retained.")


def _reject_raw_policy_record_fixture(sender, instance, raw, **kwargs):
    if raw:
        raise ValidationError(
            f"Raw fixture persistence is prohibited for {sender.__name__}."
        )


pre_save.connect(
    _reject_raw_policy_record_fixture,
    sender=AccessGrant,
    dispatch_uid="policy.reject_raw_access_grant_fixture",
)
pre_save.connect(
    _reject_raw_policy_record_fixture,
    sender=GrantEvent,
    dispatch_uid="policy.reject_raw_grant_event_fixture",
)
