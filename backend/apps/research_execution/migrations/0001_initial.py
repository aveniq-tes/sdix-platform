import uuid
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("organizations", "0001_initial"),
        ("projects", "0001_initial"),
        ("research_activity", "0002_reproducibilitysnapshot"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="ExecutionEnvironment",
            fields=[
                ("id", models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)),
                ("name", models.CharField(max_length=120)),
                ("version", models.PositiveIntegerField(default=1)),
                ("description", models.TextField(blank=True, max_length=2000)),
                ("runtime", models.CharField(max_length=16, choices=[("python", "Python"), ("r", "R"), ("container", "Container")])),
                ("runtime_version", models.CharField(max_length=80)),
                ("container_image", models.CharField(max_length=500, blank=True)),
                ("container_image_digest", models.CharField(max_length=71, blank=True)),
                ("source_repository_url", models.URLField(max_length=1000, blank=True)),
                ("source_revision", models.CharField(max_length=64, blank=True)),
                ("dependency_lock_uri", models.URLField(max_length=1000, blank=True)),
                ("dependency_lock_sha256", models.CharField(max_length=64, blank=True)),
                ("dependencies", models.JSONField(default=dict, blank=True)),
                ("hardware_profile", models.JSONField(default=dict, blank=True)),
                ("environment_variable_names", models.JSONField(default=list, blank=True)),
                ("profile_sha256", models.CharField(max_length=64, editable=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("created_by", models.ForeignKey(to=settings.AUTH_USER_MODEL, on_delete=django.db.models.deletion.PROTECT, related_name="sdix_execution_environments_created")),
                ("organization", models.ForeignKey(to="organizations.organization", on_delete=django.db.models.deletion.PROTECT, related_name="execution_environments")),
            ],
            options={"ordering": ["name", "created_at"]},
        ),
        migrations.AddConstraint(
            model_name="executionenvironment",
            constraint=models.UniqueConstraint(fields=("organization", "name", "version"), name="exec_env_org_name_version_uniq"),
        ),
        migrations.AddConstraint(
            model_name="executionenvironment",
            constraint=models.CheckConstraint(condition=models.Q(("version__gte", 1)), name="exec_env_version_positive"),
        ),
        migrations.CreateModel(
            name="ResearchExecution",
            fields=[
                ("id", models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)),
                ("snapshot_sha256", models.CharField(max_length=64)),
                ("environment_sha256", models.CharField(max_length=64)),
                ("entrypoint", models.CharField(max_length=500)),
                ("parameters", models.JSONField(default=dict, blank=True)),
                ("state", models.CharField(max_length=16, default="planned", choices=[("planned", "Planned"), ("queued", "Queued"), ("running", "Running"), ("succeeded", "Succeeded"), ("failed", "Failed"), ("cancelled", "Cancelled")])),
                ("output_manifest", models.JSONField(default=dict, blank=True)),
                ("error_code", models.CharField(max_length=80, blank=True)),
                ("executor_name", models.CharField(max_length=120, blank=True)),
                ("executor_version", models.CharField(max_length=80, blank=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("started_at", models.DateTimeField(null=True, blank=True)),
                ("finished_at", models.DateTimeField(null=True, blank=True)),
                ("environment", models.ForeignKey(to="research_execution.executionenvironment", on_delete=django.db.models.deletion.PROTECT, related_name="executions")),
                ("project", models.ForeignKey(to="projects.researchproject", on_delete=django.db.models.deletion.PROTECT, related_name="executions")),
                ("requested_by", models.ForeignKey(to=settings.AUTH_USER_MODEL, on_delete=django.db.models.deletion.PROTECT, related_name="sdix_research_executions_requested")),
                ("snapshot", models.ForeignKey(to="research_activity.reproducibilitysnapshot", on_delete=django.db.models.deletion.PROTECT, related_name="executions")),
            ],
            options={"ordering": ["-created_at"]},
        ),
        migrations.AddIndex(
            model_name="researchexecution",
            index=models.Index(fields=["project", "state", "created_at"], name="res_exec_proj_state_idx"),
        ),
    ]
