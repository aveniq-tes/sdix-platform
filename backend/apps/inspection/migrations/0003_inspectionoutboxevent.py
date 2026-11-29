import uuid

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("inspection", "0002_inspectionrun_attempt_count"),
    ]

    operations = [
        migrations.CreateModel(
            name="InspectionOutboxEvent",
            fields=[
                ("id", models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)),
                ("event_type", models.CharField(max_length=80)),
                ("aggregate_id", models.UUIDField()),
                ("payload", models.JSONField(default=dict, blank=True)),
                ("attempts", models.PositiveSmallIntegerField(default=0)),
                ("status", models.CharField(max_length=16, default="pending", choices=[("pending", "Pending"), ("published", "Published"), ("dead", "Dead letter") ])),
                ("next_attempt_at", models.DateTimeField()),
                ("last_error", models.CharField(max_length=240, blank=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("published_at", models.DateTimeField(null=True, blank=True)),
            ],
            options={
                "ordering": ["created_at"],
                "indexes": [
                    models.Index(fields=["status", "next_attempt_at"], name="inspect_outbox_due_idx"),
                ],
                "constraints": [
                    models.UniqueConstraint(fields=["event_type", "aggregate_id"], name="inspect_outbox_event_uniq"),
                ],
            },
        ),
    ]
