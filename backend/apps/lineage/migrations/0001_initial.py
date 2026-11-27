import uuid
from django.conf import settings
from django.db import migrations,models
import django.db.models.deletion
class Migration(migrations.Migration):
 initial=True
 dependencies=[("organizations","0001_initial"),("datasets","0001_initial"),migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
 operations=[
  migrations.CreateModel(name="LineageEvent",fields=[
   ("id",models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False,serialize=False)),("run_id",models.UUIDField()),
   ("job_namespace",models.CharField(max_length=255)),("job_name",models.CharField(max_length=255)),
   ("event_type",models.CharField(max_length=16,choices=[("START","Start"),("RUNNING","Running"),("COMPLETE","Complete"),("ABORT","Abort"),("FAIL","Fail"),("OTHER","Other")])),
   ("event_time",models.DateTimeField()),("producer",models.URLField(max_length=1000,blank=True)),("schema_url",models.URLField(max_length=1000,blank=True)),
   ("facets_summary",models.JSONField(default=dict,blank=True)),("event_hash",models.CharField(max_length=64)),("received_at",models.DateTimeField(auto_now_add=True)),
   ("created_by",models.ForeignKey(to=settings.AUTH_USER_MODEL,on_delete=django.db.models.deletion.PROTECT,related_name="sdix_lineage_events")),
   ("organization",models.ForeignKey(to="organizations.organization",on_delete=django.db.models.deletion.PROTECT,related_name="lineage_events")),
  ],options={"ordering":["-event_time","-received_at"]}),
  migrations.CreateModel(name="LineageDatasetNode",fields=[
   ("id",models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False,serialize=False)),("namespace",models.CharField(max_length=255)),("name",models.CharField(max_length=512)),
   ("mapped_at",models.DateTimeField(null=True,blank=True)),("created_at",models.DateTimeField(auto_now_add=True)),("updated_at",models.DateTimeField(auto_now=True)),
   ("mapped_by",models.ForeignKey(to=settings.AUTH_USER_MODEL,on_delete=django.db.models.deletion.PROTECT,null=True,blank=True,related_name="sdix_lineage_mappings")),
   ("mapped_dataset",models.ForeignKey(to="datasets.dataset",on_delete=django.db.models.deletion.PROTECT,null=True,blank=True,related_name="lineage_nodes")),
   ("mapped_version",models.ForeignKey(to="datasets.datasetversion",on_delete=django.db.models.deletion.PROTECT,null=True,blank=True,related_name="lineage_nodes")),
   ("organization",models.ForeignKey(to="organizations.organization",on_delete=django.db.models.deletion.PROTECT,related_name="lineage_datasets")),
  ],options={"ordering":["namespace","name"]}),
  migrations.CreateModel(name="LineageMappingHistory",fields=[
   ("id",models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False,serialize=False)),("created_at",models.DateTimeField(auto_now_add=True)),
   ("actor",models.ForeignKey(to=settings.AUTH_USER_MODEL,on_delete=django.db.models.deletion.PROTECT,related_name="sdix_lineage_mapping_events")),
   ("new_dataset",models.ForeignKey(to="datasets.dataset",on_delete=django.db.models.deletion.PROTECT,related_name="lineage_new_mappings")),
   ("new_version",models.ForeignKey(to="datasets.datasetversion",on_delete=django.db.models.deletion.PROTECT,null=True,blank=True,related_name="lineage_new_mappings")),
   ("node",models.ForeignKey(to="lineage.lineagedatasetnode",on_delete=django.db.models.deletion.PROTECT,related_name="mapping_history")),
   ("prior_dataset",models.ForeignKey(to="datasets.dataset",on_delete=django.db.models.deletion.PROTECT,null=True,blank=True,related_name="lineage_prior_mappings")),
   ("prior_version",models.ForeignKey(to="datasets.datasetversion",on_delete=django.db.models.deletion.PROTECT,null=True,blank=True,related_name="lineage_prior_mappings")),
  ],options={"ordering":["-created_at"]}),
  migrations.CreateModel(name="LineageEventDataset",fields=[
   ("id",models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False,serialize=False)),("direction",models.CharField(max_length=8,choices=[("input","Input"),("output","Output")])),("ordinal",models.PositiveSmallIntegerField(default=0)),("facets_summary",models.JSONField(default=dict,blank=True)),
   ("event",models.ForeignKey(to="lineage.lineageevent",on_delete=django.db.models.deletion.PROTECT,related_name="dataset_observations")),
   ("node",models.ForeignKey(to="lineage.lineagedatasetnode",on_delete=django.db.models.deletion.PROTECT,related_name="observations")),
  ]),
  migrations.AddConstraint(model_name="lineageevent",constraint=models.UniqueConstraint(fields=("organization","event_hash"),name="lineage_org_eventhash_unique")),
  migrations.AddIndex(model_name="lineageevent",index=models.Index(fields=["organization","run_id"],name="lineage_org_run_idx")),
  migrations.AddIndex(model_name="lineageevent",index=models.Index(fields=["organization","job_namespace","job_name"],name="lineage_org_job_idx")),
  migrations.AddConstraint(model_name="lineagedatasetnode",constraint=models.UniqueConstraint(fields=("organization","namespace","name"),name="lineage_org_namespace_name_unique")),
  migrations.AddConstraint(model_name="lineageeventdataset",constraint=models.UniqueConstraint(fields=("event","direction","ordinal"),name="lineage_event_direction_ordinal_unique")),
 ]
