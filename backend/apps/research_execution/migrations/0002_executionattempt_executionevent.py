import uuid
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("research_execution", "0001_initial"),
    ]

    operations = [
        migrations.CreateModel(
            name="ExecutionAttempt",
            fields=[
                ("id", models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)),
                ("attempt_number", models.PositiveIntegerField()),
                ("state", models.CharField(max_length=20, default="queued", choices=[("queued", "Queued"), ("claimed", "Claimed"), ("running", "Running"), ("succeeded", "Succeeded"), ("failed", "Failed"), ("cancelled", "Cancelled"), ("lease_expired", "Lease expired")])),
                ("snapshot_sha256", models.CharField(max_length=64)),
                ("environment_sha256", models.CharField(max_length=64)),
                ("executor_identity", models.CharField(max_length=160, blank=True)),
                ("lease_token_sha256", models.CharField(max_length=64, blank=True)),
                ("lease_expires_at", models.DateTimeField(null=True, blank=True)),
                ("heartbeat_at", models.DateTimeField(null=True, blank=True)),
                ("started_at", models.DateTimeField(null=True, blank=True)),
                ("finished_at", models.DateTimeField(null=True, blank=True)),
                ("output_manifest", models.JSONField(default=dict, blank=True)),
                ("error_code", models.CharField(max_length=80, blank=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("execution", models.ForeignKey(to="research_execution.researchexecution", on_delete=django.db.models.deletion.PROTECT, related_name="attempts")),
            ],
            options={"ordering": ["attempt_number"]},
        ),
        migrations.AddConstraint(model_name="executionattempt", constraint=models.UniqueConstraint(fields=("execution", "attempt_number"), name="exec_attempt_number_uniq")),
        migrations.AddConstraint(model_name="executionattempt", constraint=models.CheckConstraint(condition=models.Q(("attempt_number__gte", 1)), name="exec_attempt_number_positive")),
        migrations.AddIndex(model_name="executionattempt", index=models.Index(fields=["state", "lease_expires_at"], name="exec_attempt_lease_idx")),
        migrations.CreateModel(
            name="ExecutionEvent",
            fields=[
                ("id", models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)),
                ("event_type", models.CharField(max_length=64)),
                ("actor_type", models.CharField(max_length=20, choices=[("user", "User"), ("executor", "Executor"), ("system", "System")])),
                ("actor_identity", models.CharField(max_length=160, blank=True)),
                ("metadata", models.JSONField(default=dict, blank=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("attempt", models.ForeignKey(to="research_execution.executionattempt", on_delete=django.db.models.deletion.PROTECT, null=True, blank=True, related_name="events")),
                ("execution", models.ForeignKey(to="research_execution.researchexecution", on_delete=django.db.models.deletion.PROTECT, related_name="execution_events")),
            ],
            options={"ordering": ["created_at", "id"]},
        ),
        migrations.AddIndex(model_name="executionevent", index=models.Index(fields=["execution", "created_at"], name="exec_event_exec_time_idx")),
    ]
