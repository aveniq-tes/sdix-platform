import hashlib
import json
import uuid
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from apps.organizations.models import Membership

class InspectionRun(models.Model):
    class State(models.TextChoices):
        QUEUED='queued','Queued'
        RUNNING='running','Running'
        COMPLETED='completed','Completed'
        FAILED='failed','Failed'
        CANCELLED='cancelled','Cancelled'
    id=models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False)
    organization=models.ForeignKey('organizations.Organization',on_delete=models.PROTECT,related_name='inspection_runs')
    dataset_version=models.ForeignKey('datasets.DatasetVersion',on_delete=models.PROTECT,related_name='inspection_runs')
    artifact=models.ForeignKey('intake.Artifact',on_delete=models.PROTECT,related_name='inspection_runs')
    requested_by=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT,related_name='sdix_inspection_runs')
    state=models.CharField(max_length=16,choices=State.choices,default=State.QUEUED)
    inspector_name=models.CharField(max_length=80,blank=True)
    inspector_version=models.CharField(max_length=80,blank=True)
    config=models.JSONField(default=dict,blank=True)
    summary=models.JSONField(default=dict,blank=True)
    error_code=models.CharField(max_length=80,blank=True)
    attempt_count=models.PositiveSmallIntegerField(default=0)
    artifact_storage_key=models.CharField(max_length=512,blank=True)
    artifact_checksum_sha256=models.CharField(max_length=64,blank=True)
    artifact_byte_size=models.PositiveBigIntegerField(null=True,blank=True)
    verified_sha256=models.CharField(max_length=64,blank=True)
    verified_byte_size=models.PositiveBigIntegerField(null=True,blank=True)
    lease_token=models.UUIDField(null=True,blank=True,editable=False)
    created_at=models.DateTimeField(auto_now_add=True)
    started_at=models.DateTimeField(null=True,blank=True)
    finished_at=models.DateTimeField(null=True,blank=True)
    class Meta:
        ordering=['-created_at']
        indexes=[models.Index(fields=['organization','created_at'],name='inspect_org_created_idx'),models.Index(fields=['state','created_at'],name='inspect_state_created_idx')]
    def save(self,*args,**kwargs):
        if self._state.adding:
            if self.dataset_version.dataset.organization_id!=self.organization_id: raise ValidationError('Inspection run must be tenant-scoped to its dataset version.')
            if self.artifact.dataset_version_id!=self.dataset_version_id: raise ValidationError('Artifact must belong to the selected dataset version.')
            if self.artifact.state!='clean': raise ValidationError('Only scanner-clean artifacts may be inspected.')
        else:
            old=type(self).objects.filter(pk=self.pk).first()
            if not old: raise ValidationError('Inspection run not found.')
            immutable=['organization_id','dataset_version_id','artifact_id','requested_by_id','config','artifact_storage_key','artifact_checksum_sha256','artifact_byte_size','created_at']
            if any(getattr(old,f)!=getattr(self,f) for f in immutable): raise ValidationError('Inspection run inputs are immutable.')
            if old.verified_sha256 and self.verified_sha256!=old.verified_sha256: raise ValidationError('Verified SHA-256 provenance is immutable.')
            if old.verified_byte_size is not None and self.verified_byte_size!=old.verified_byte_size: raise ValidationError('Verified byte-size provenance is immutable.')
            allowed={self.State.QUEUED:{self.State.RUNNING,self.State.FAILED,self.State.CANCELLED},self.State.RUNNING:{self.State.COMPLETED,self.State.FAILED,self.State.CANCELLED},self.State.COMPLETED:set(),self.State.FAILED:set(),self.State.CANCELLED:set()}
            if old.state!=self.state and self.state not in allowed.get(old.state,set()): raise ValidationError('Invalid inspection run transition.')
        super().save(*args,**kwargs)
    def delete(self,*args,**kwargs): raise ValidationError('Inspection runs are retained.')

def finding_identity_key(*, code, category, locator):
    identity = json.dumps(
        {"code": code, "category": category, "locator": locator or {}},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    )
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


class Finding(models.Model):
    class Severity(models.TextChoices):
        INFO='info','Info'
        LOW='low','Low'
        MEDIUM='medium','Medium'
        HIGH='high','High'
        CRITICAL='critical','Critical'
    id=models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False)
    run=models.ForeignKey(InspectionRun,on_delete=models.PROTECT,related_name='findings')
    identity_key=models.CharField(max_length=64)
    code=models.CharField(max_length=80)
    category=models.CharField(max_length=40)
    severity=models.CharField(max_length=12,choices=Severity.choices)
    title=models.CharField(max_length=240)
    description=models.TextField(max_length=3000)
    recommendation=models.TextField(blank=True,max_length=2000)
    locator=models.JSONField(default=dict,blank=True)
    confidence=models.DecimalField(max_digits=4,decimal_places=3,null=True,blank=True)
    created_at=models.DateTimeField(auto_now_add=True)
    class Meta:
        ordering=['-created_at']
        indexes=[models.Index(fields=['run','severity'],name='finding_run_severity_idx')]
        constraints=[
            models.UniqueConstraint(
                fields=['run','identity_key'],
                name='finding_run_identity_unique',
            ),
        ]
    def save(self,*args,**kwargs):
        if not self._state.adding: raise ValidationError('Inspector findings are immutable.')
        expected_identity=finding_identity_key(code=self.code,category=self.category,locator=self.locator)
        if self.identity_key and self.identity_key!=expected_identity:
            raise ValidationError('Finding identity must match its code, category, and locator.')
        self.identity_key=expected_identity
        if self.confidence is not None and not (0<=self.confidence<=1): raise ValidationError('Confidence must be between 0 and 1.')
        super().save(*args,**kwargs)
    def delete(self,*args,**kwargs): raise ValidationError('Findings are retained.')

class FindingReview(models.Model):
    class Status(models.TextChoices):
        ACKNOWLEDGED='acknowledged','Acknowledged'
        RESOLVED='resolved','Resolved'
        FALSE_POSITIVE='false_positive','False positive'
        OPEN='open','Open'
    id=models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False)
    finding=models.ForeignKey(Finding,on_delete=models.PROTECT,related_name='reviews')
    status=models.CharField(max_length=16,choices=Status.choices)
    rationale=models.TextField(max_length=3000)
    reviewer=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT,related_name='sdix_finding_reviews')
    created_at=models.DateTimeField(auto_now_add=True)
    class Meta:
        ordering=['-created_at']
    def save(self,*args,**kwargs):
        if not self._state.adding: raise ValidationError('Finding reviews are append-only.')
        if not Membership.objects.filter(organization=self.finding.run.organization,user=self.reviewer,is_active=True).exists(): raise ValidationError('Reviewer must be an active organisation member.')
        super().save(*args,**kwargs)
    def delete(self,*args,**kwargs): raise ValidationError('Finding reviews are append-only.')


class InspectionOutboxEvent(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        PUBLISHED = "published", "Published"
        DEAD = "dead", "Dead letter"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    event_type = models.CharField(max_length=80)
    aggregate_id = models.UUIDField()
    payload = models.JSONField(default=dict, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    next_attempt_at = models.DateTimeField()
    last_error = models.CharField(max_length=240, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    published_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["created_at"]
        indexes = [
            models.Index(fields=["status", "next_attempt_at"], name="inspect_outbox_due_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["event_type", "aggregate_id"],
                name="inspect_outbox_event_uniq",
            ),
        ]

    def __str__(self):
        return f"{self.event_type}:{self.aggregate_id} ({self.status})"
