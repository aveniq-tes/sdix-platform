import uuid

from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("projects", "0001_initial"),
        ("datasets", "0001_initial"),
        ("inspection", "0003_inspectionoutboxevent"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="ResearchActivity",
            fields=[
                ("id", models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)),
                ("activity_type", models.CharField(max_length=16, choices=[("protocol", "Methodology / protocol"), ("observation", "Observation"), ("experiment", "Experiment"), ("decision", "Research decision"), ("note", "Research note")])),
                ("title", models.CharField(max_length=200)),
                ("content", models.TextField(blank=True, max_length=12000)),
                ("details", models.JSONField(default=dict, blank=True)),
                ("occurred_at", models.DateTimeField()),
                ("recorded_at", models.DateTimeField(auto_now_add=True)),
                ("dataset_version", models.ForeignKey(to="datasets.datasetversion", on_delete=django.db.models.deletion.PROTECT, related_name="research_activities", null=True, blank=True)),
                ("inspection_run", models.ForeignKey(to="inspection.inspectionrun", on_delete=django.db.models.deletion.PROTECT, related_name="research_activities", null=True, blank=True)),
                ("project", models.ForeignKey(to="projects.researchproject", on_delete=django.db.models.deletion.PROTECT, related_name="activities")),
                ("recorded_by", models.ForeignKey(to=settings.AUTH_USER_MODEL, on_delete=django.db.models.deletion.PROTECT, related_name="sdix_research_activities")),
                ("supersedes", models.ForeignKey(to="research_activity.researchactivity", on_delete=django.db.models.deletion.PROTECT, related_name="corrections", null=True, blank=True)),
            ],
            options={"ordering": ["occurred_at", "recorded_at", "id"]},
        ),
        migrations.AddIndex(
            model_name="researchactivity",
            index=models.Index(fields=["project", "occurred_at"], name="activity_project_time_idx"),
        ),
        migrations.AddIndex(
            model_name="researchactivity",
            index=models.Index(fields=["project", "activity_type", "recorded_at"], name="activity_project_type_idx"),
        ),
    ]
