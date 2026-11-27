import uuid,hashlib,json
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from apps.organizations.models import Organization
class ReadinessAssessment(models.Model):
 class Outcome(models.TextChoices):
  ELIGIBLE="eligible","Eligible"
  CONDITIONAL="eligible_with_conditions","Eligible with conditions"
  REVIEW="requires_human_review","Requires human review"
  BLOCKED="blocked","Blocked"
  INSUFFICIENT="insufficient_evidence","Insufficient evidence"
 id=models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False)
 organization=models.ForeignKey(Organization,on_delete=models.PROTECT,related_name="readiness_assessments")
 dataset_version=models.ForeignKey("datasets.DatasetVersion",on_delete=models.PROTECT,related_name="readiness_assessments")
 requested_by=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT,related_name="sdix_readiness_requested")
 subject_user=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT,related_name="sdix_readiness_subject")
 purpose=models.CharField(max_length=32)
 action=models.CharField(max_length=32)
 declared_context=models.JSONField(default=dict,blank=True)
 outcome=models.CharField(max_length=32,choices=Outcome.choices)
 profile_version=models.CharField(max_length=32,default="sdix-readiness-profiles-0.1")
 engine_version=models.CharField(max_length=32,default="sdix-readiness-engine-0.1")
 snapshot=models.JSONField()
 checksum_sha256=models.CharField(max_length=64)
 created_at=models.DateTimeField(auto_now_add=True)
 class Meta:
  ordering=["-created_at"]
  indexes=[models.Index(fields=["organization","created_at"],name="readiness_org_created_idx"),models.Index(fields=["dataset_version","purpose","created_at"],name="readiness_version_purpose_idx")]
 def save(self,*args,**kwargs):
  if not self._state.adding: raise ValidationError("Assessment snapshots are immutable.")
  if self.dataset_version.dataset.organization_id!=self.organization_id: raise ValidationError("Tenant must match dataset version.")
  digest=hashlib.sha256(json.dumps(self.snapshot,sort_keys=True,separators=(",",":"),ensure_ascii=False,default=str).encode()).hexdigest()
  if self.checksum_sha256 and self.checksum_sha256!=digest: raise ValidationError("Snapshot checksum mismatch.")
  self.checksum_sha256=digest
  super().save(*args,**kwargs)
 def delete(self,*args,**kwargs): raise ValidationError("Assessment snapshots are retained.")
