import uuid

from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("organizations", "0001_initial"),
        ("datasets", "0001_initial"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="ResearchProject",
            fields=[
                ("id", models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)),
                ("title", models.CharField(max_length=200)),
                ("abstract", models.TextField(blank=True)),
                ("research_question", models.TextField(blank=True)),
                ("objectives", models.JSONField(default=list, blank=True)),
                ("status", models.CharField(max_length=16, choices=[("planning", "Planning"), ("active", "Active"), ("completed", "Completed"), ("archived", "Archived")], default="planning")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("created_by", models.ForeignKey(to=settings.AUTH_USER_MODEL, on_delete=django.db.models.deletion.PROTECT, related_name="sdix_research_projects_created")),
                ("organization", models.ForeignKey(to="organizations.organization", on_delete=django.db.models.deletion.PROTECT, related_name="research_projects")),
            ],
            options={"ordering": ["-updated_at", "-created_at"]},
        ),
        migrations.CreateModel(
            name="ProjectDataset",
            fields=[
                ("id", models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)),
                ("purpose", models.CharField(max_length=500, blank=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("added_by", models.ForeignKey(to=settings.AUTH_USER_MODEL, on_delete=django.db.models.deletion.PROTECT, related_name="sdix_project_dataset_links_created")),
                ("dataset_version", models.ForeignKey(to="datasets.datasetversion", on_delete=django.db.models.deletion.PROTECT, related_name="research_project_links")),
                ("project", models.ForeignKey(to="projects.researchproject", on_delete=django.db.models.deletion.PROTECT, related_name="dataset_links")),
            ],
            options={"ordering": ["created_at"]},
        ),
        migrations.AddIndex(
            model_name="researchproject",
            index=models.Index(fields=["organization", "status", "updated_at"], name="projects_org_status_updated_idx"),
        ),
        migrations.AddIndex(
            model_name="projectdataset",
            index=models.Index(fields=["project", "created_at"], name="project_dataset_created_idx"),
        ),
        migrations.AddConstraint(
            model_name="projectdataset",
            constraint=models.UniqueConstraint(fields=("project", "dataset_version"), name="project_dataset_version_unique"),
        ),
    ]
