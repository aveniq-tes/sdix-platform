import uuid

import django.utils.timezone
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    # Migrations 0002 and 0003 were never committed to this repository, so
    # this migration depends directly on 0001. Databases that already recorded
    # those two migrations remain consistent: Django ignores applied
    # migrations that are not on disk.
    dependencies = [
        ("intake", "0001_initial"),
    ]

    operations = [
        migrations.CreateModel(
            name="ArtifactScanOutboxEvent",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("status", models.CharField(
                    choices=[("pending", "Pending"), ("published", "Published"), ("dead", "Dead letter")],
                    default="pending",
                    max_length=16,
                )),
                ("attempts", models.PositiveSmallIntegerField(default=0)),
                ("next_attempt_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("published_at", models.DateTimeField(blank=True, null=True)),
                ("last_error", models.CharField(blank=True, max_length=240)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("artifact", models.OneToOneField(
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name="scan_outbox_event",
                    to="intake.artifact",
                )),
            ],
            options={"ordering": ["created_at"]},
        ),
        migrations.AddIndex(
            model_name="artifactscanoutboxevent",
            index=models.Index(
                fields=["status", "next_attempt_at", "created_at"],
                name="intake_scan_outbox_due_idx",
            ),
        ),
    ]
