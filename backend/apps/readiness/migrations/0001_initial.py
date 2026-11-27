import uuid
from django.conf import settings
from django.db import migrations,models
import django.db.models.deletion
class Migration(migrations.Migration):
 initial=True
 dependencies=[("organizations","0001_initial"),("datasets","0001_initial"),migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
 operations=[migrations.CreateModel(name="ReadinessAssessment",fields=[
 ("id",models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False,serialize=False)),
 ("purpose",models.CharField(max_length=32)),("action",models.CharField(max_length=32)),
 ("declared_context",models.JSONField(default=dict,blank=True)),
 ("outcome",models.CharField(max_length=32,choices=[("eligible","Eligible"),("eligible_with_conditions","Eligible with conditions"),("requires_human_review","Requires human review"),("blocked","Blocked"),("insufficient_evidence","Insufficient evidence")])),
 ("profile_version",models.CharField(max_length=32,default="sdix-readiness-profiles-0.1")),
 ("engine_version",models.CharField(max_length=32,default="sdix-readiness-engine-0.1")),
 ("snapshot",models.JSONField()),("checksum_sha256",models.CharField(max_length=64)),("created_at",models.DateTimeField(auto_now_add=True)),
 ("dataset_version",models.ForeignKey(to="datasets.datasetversion",on_delete=django.db.models.deletion.PROTECT,related_name="readiness_assessments")),
 ("organization",models.ForeignKey(to="organizations.organization",on_delete=django.db.models.deletion.PROTECT,related_name="readiness_assessments")),
 ("requested_by",models.ForeignKey(to=settings.AUTH_USER_MODEL,on_delete=django.db.models.deletion.PROTECT,related_name="sdix_readiness_requested")),
 ("subject_user",models.ForeignKey(to=settings.AUTH_USER_MODEL,on_delete=django.db.models.deletion.PROTECT,related_name="sdix_readiness_subject")),
 ]),
 migrations.AlterModelOptions(name="readinessassessment",options={"ordering":["-created_at"]}),
 migrations.AddIndex(model_name="readinessassessment",index=models.Index(fields=["organization","created_at"],name="readiness_org_created_idx")),
 migrations.AddIndex(model_name="readinessassessment",index=models.Index(fields=["dataset_version","purpose","created_at"],name="readiness_version_purpose_idx")),
 ]
