import uuid
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("artifact_reviews", "0003_artifactreviewfile_artifact"),
        ("organizations", "0001_initial"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="ArtifactPromotion",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("destination_type", models.CharField(choices=[("project", "Research project"), ("dataset", "Dataset")], max_length=16)),
                ("destination_id", models.UUIDField()),
                ("idempotency_key", models.CharField(max_length=128)),
                ("manifest_sha256", models.CharField(max_length=64)),
                ("status", models.CharField(choices=[("requested", "Requested"), ("copying", "Copying"), ("storage_verified", "Storage verified"), ("registered_private", "Registered privately"), ("failed", "Failed"), ("integrity_failed", "Integrity failed"), ("cancelled", "Cancelled")], default="requested", max_length=24)),
                ("failure_code", models.CharField(blank=True, max_length=64)),
                ("attempts", models.PositiveSmallIntegerField(default=0)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("completed_at", models.DateTimeField(blank=True, null=True)),
                ("organization", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="artifact_promotions", to="organizations.organization")),
                ("requester", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="artifact_promotions_requested", to=settings.AUTH_USER_MODEL)),
                ("review", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="promotions", to="artifact_reviews.artifactreview")),
            ],
            options={
                "ordering": ["-created_at"],
                "indexes": [
                    models.Index(fields=["organization", "status", "created_at"], name="prom_org_status_created_idx"),
                    models.Index(fields=["review", "destination_type", "destination_id"], name="prom_review_dest_idx"),
                ],
            },
        ),
        migrations.AddConstraint(
            model_name="artifactpromotion",
            constraint=models.UniqueConstraint(fields=("organization", "idempotency_key"), name="prom_org_idempotency_unique"),
        ),
        migrations.CreateModel(
            name="ArtifactPromotionEvent",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("event_type", models.CharField(max_length=40)),
                ("from_status", models.CharField(blank=True, max_length=24)),
                ("to_status", models.CharField(max_length=24)),
                ("reason", models.CharField(blank=True, max_length=1000)),
                ("manifest_sha256", models.CharField(max_length=64)),
                ("metadata", models.JSONField(blank=True, default=dict)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("actor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="artifact_promotion_events", to=settings.AUTH_USER_MODEL)),
                ("promotion", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="events", to="artifact_reviews.artifactpromotion")),
            ],
            options={
                "ordering": ["created_at"],
                "indexes": [models.Index(fields=["promotion", "created_at"], name="prom_event_created_idx")],
            },
        ),
    ]
