import uuid,hashlib,json
from django.conf import settings
from django.db import migrations,models
import django.db.models.deletion
class Migration(migrations.Migration):
 dependencies=[("policy","0003_alter_grantevent_options"),("organizations","0001_initial"),("datasets","0001_initial"),migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
 operations=[migrations.CreateModel(name="PolicyChangeSimulation",fields=[
  ("id",models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False,serialize=False)),
  ("operation",models.CharField(max_length=12,choices=[("grant","Proposed grant"),("revoke","Simulated revoke")])),
  ("action",models.CharField(max_length=32)),("purpose",models.CharField(max_length=32)),
  ("proposed_grant",models.JSONField(default=dict,blank=True)),("snapshot",models.JSONField()),
  ("checksum_sha256",models.CharField(max_length=64)),("created_at",models.DateTimeField(auto_now_add=True)),
  ("dataset",models.ForeignKey(to="datasets.dataset",on_delete=django.db.models.deletion.PROTECT,related_name="policy_change_simulations")),
  ("dataset_version",models.ForeignKey(to="datasets.datasetversion",on_delete=django.db.models.deletion.PROTECT,null=True,blank=True,related_name="policy_change_simulations")),
  ("organization",models.ForeignKey(to="organizations.organization",on_delete=django.db.models.deletion.PROTECT,related_name="policy_change_simulations")),
  ("requested_by",models.ForeignKey(to=settings.AUTH_USER_MODEL,on_delete=django.db.models.deletion.PROTECT,related_name="sdix_policy_change_simulations")),
  ("subject_user",models.ForeignKey(to=settings.AUTH_USER_MODEL,on_delete=django.db.models.deletion.PROTECT,null=True,blank=True,related_name="sdix_policy_change_subject")),
  ("target_grant",models.ForeignKey(to="policy.accessgrant",on_delete=django.db.models.deletion.PROTECT,null=True,blank=True,related_name="change_simulations")),
 ],options={"ordering":["-created_at"]}),
 migrations.AddIndex(model_name="policychangesimulation",index=models.Index(fields=["organization","created_at"],name="policychange_org_created_idx")),
 ]
