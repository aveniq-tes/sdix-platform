import uuid
from django.conf import settings
from django.db import migrations,models
import django.db.models.deletion
class Migration(migrations.Migration):
 initial=True
 dependencies=[("organizations","0001_initial"),("audit","0001_initial"),migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
 operations=[
 migrations.CreateModel(name="ArtifactReview",fields=[("id",models.UUIDField(default=uuid.uuid4,editable=False,primary_key=True,serialize=False)),("quarantine_reference",models.CharField(max_length=500)),("manifest_sha256",models.CharField(db_index=True,max_length=64)),("manifest_snapshot",models.JSONField()),("inspection_report",models.JSONField(default=dict)),("status",models.CharField(choices=[("blocked","Blocked"),("review_pending","Review pending"),("approved","Approved"),("rejected","Rejected")],db_index=True,default="blocked",max_length=20)),("created_at",models.DateTimeField(auto_now_add=True)),("updated_at",models.DateTimeField(auto_now=True)),("created_by",models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name="artifact_reviews_created",to=settings.AUTH_USER_MODEL)),("organization",models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name="artifact_reviews",to="organizations.organization"))],options={"ordering":["-created_at"]}),
 migrations.AddConstraint(model_name="artifactreview",constraint=models.UniqueConstraint(fields=("organization","manifest_sha256"),name="artifact_review_org_manifest_unique")),
 migrations.AddIndex(model_name="artifactreview",index=models.Index(fields=["organization","status","created_at"],name="artrev_org_status_created_idx")),
 migrations.CreateModel(name="ArtifactReviewEvent",fields=[("id",models.UUIDField(default=uuid.uuid4,editable=False,primary_key=True,serialize=False)),("event_type",models.CharField(max_length=40)),("from_status",models.CharField(blank=True,max_length=20)),("to_status",models.CharField(max_length=20)),("reason",models.TextField()),("manifest_sha256",models.CharField(max_length=64)),("metadata",models.JSONField(blank=True,default=dict)),("created_at",models.DateTimeField(auto_now_add=True,db_index=True)),("actor",models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name="artifact_review_events",to=settings.AUTH_USER_MODEL)),("review",models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name="events",to="artifact_reviews.artifactreview"))],options={"ordering":["created_at"]}),
 migrations.AddIndex(model_name="artifactreviewevent",index=models.Index(fields=["review","created_at"],name="arrev_evt_review_created"))]
