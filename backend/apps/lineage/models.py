import uuid
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from apps.organizations.models import Organization
class LineageEvent(models.Model):
 class EventType(models.TextChoices):
  START="START","Start"
  RUNNING="RUNNING","Running"
  COMPLETE="COMPLETE","Complete"
  ABORT="ABORT","Abort"
  FAIL="FAIL","Fail"
  OTHER="OTHER","Other"
 id=models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False)
 organization=models.ForeignKey(Organization,on_delete=models.PROTECT,related_name="lineage_events")
 run_id=models.UUIDField()
 job_namespace=models.CharField(max_length=255)
 job_name=models.CharField(max_length=255)
 event_type=models.CharField(max_length=16,choices=EventType.choices)
 event_time=models.DateTimeField()
 producer=models.URLField(max_length=1000,blank=True)
 schema_url=models.URLField(max_length=1000,blank=True)
 facets_summary=models.JSONField(default=dict,blank=True)
 event_hash=models.CharField(max_length=64)
 created_by=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT,related_name="sdix_lineage_events")
 received_at=models.DateTimeField(auto_now_add=True)
 class Meta:
  ordering=["-event_time","-received_at"]
  constraints=[models.UniqueConstraint(fields=["organization","event_hash"],name="lineage_org_eventhash_unique")]
  indexes=[models.Index(fields=["organization","run_id"],name="lineage_org_run_idx"),models.Index(fields=["organization","job_namespace","job_name"],name="lineage_org_job_idx")]
 def save(self,*args,**kwargs):
  if not self._state.adding:raise ValidationError("Lineage events are append-only.")
  super().save(*args,**kwargs)
 def delete(self,*args,**kwargs):raise ValidationError("Lineage event history is retained.")
class LineageDatasetNode(models.Model):
 id=models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False)
 organization=models.ForeignKey(Organization,on_delete=models.PROTECT,related_name="lineage_datasets")
 namespace=models.CharField(max_length=255)
 name=models.CharField(max_length=512)
 mapped_dataset=models.ForeignKey("datasets.Dataset",on_delete=models.PROTECT,null=True,blank=True,related_name="lineage_nodes")
 mapped_version=models.ForeignKey("datasets.DatasetVersion",on_delete=models.PROTECT,null=True,blank=True,related_name="lineage_nodes")
 mapped_by=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT,null=True,blank=True,related_name="sdix_lineage_mappings")
 mapped_at=models.DateTimeField(null=True,blank=True)
 created_at=models.DateTimeField(auto_now_add=True)
 updated_at=models.DateTimeField(auto_now=True)
 class Meta:
  ordering=["namespace","name"]
  constraints=[models.UniqueConstraint(fields=["organization","namespace","name"],name="lineage_org_namespace_name_unique")]
 def save(self,*args,**kwargs):
  if self.mapped_dataset_id and self.mapped_dataset.organization_id!=self.organization_id:raise ValidationError("Mapped dataset must belong to this tenant.")
  if self.mapped_version_id and (not self.mapped_dataset_id or self.mapped_version.dataset_id!=self.mapped_dataset_id):raise ValidationError("Mapped version must belong to the mapped dataset.")
  super().save(*args,**kwargs)
class LineageEventDataset(models.Model):
 class Direction(models.TextChoices):
  INPUT="input","Input"
  OUTPUT="output","Output"
 id=models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False)
 event=models.ForeignKey(LineageEvent,on_delete=models.PROTECT,related_name="dataset_observations")
 node=models.ForeignKey(LineageDatasetNode,on_delete=models.PROTECT,related_name="observations")
 direction=models.CharField(max_length=8,choices=Direction.choices)
 ordinal=models.PositiveSmallIntegerField(default=0)
 facets_summary=models.JSONField(default=dict,blank=True)
 class Meta:
  constraints=[models.UniqueConstraint(fields=["event","direction","ordinal"],name="lineage_event_direction_ordinal_unique")]
 def save(self,*args,**kwargs):
  if not self._state.adding:raise ValidationError("Lineage observations are append-only.")
  if self.event.organization_id!=self.node.organization_id:raise ValidationError("Event and dataset node must share tenant.")
  super().save(*args,**kwargs)
class LineageMappingHistory(models.Model):
 id=models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False)
 node=models.ForeignKey(LineageDatasetNode,on_delete=models.PROTECT,related_name="mapping_history")
 prior_dataset=models.ForeignKey("datasets.Dataset",on_delete=models.PROTECT,null=True,blank=True,related_name="lineage_prior_mappings")
 prior_version=models.ForeignKey("datasets.DatasetVersion",on_delete=models.PROTECT,null=True,blank=True,related_name="lineage_prior_mappings")
 new_dataset=models.ForeignKey("datasets.Dataset",on_delete=models.PROTECT,related_name="lineage_new_mappings")
 new_version=models.ForeignKey("datasets.DatasetVersion",on_delete=models.PROTECT,null=True,blank=True,related_name="lineage_new_mappings")
 actor=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT,related_name="sdix_lineage_mapping_events")
 created_at=models.DateTimeField(auto_now_add=True)
 class Meta:ordering=["-created_at"]
 def save(self,*args,**kwargs):
  if not self._state.adding:raise ValidationError("Lineage mapping history is append-only.")
  if self.node.organization_id!=self.new_dataset.organization_id:raise ValidationError("New mapped dataset must belong to this tenant.")
  if self.new_version_id and self.new_version.dataset_id!=self.new_dataset_id:raise ValidationError("Version must belong to new mapped dataset.")
  super().save(*args,**kwargs)
 def delete(self,*args,**kwargs):raise ValidationError("Lineage mapping history is retained.")
