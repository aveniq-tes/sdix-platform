import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class ResearchProject(models.Model):
    class Status(models.TextChoices):
        PLANNING = "planning", "Planning"
        ACTIVE = "active", "Active"
        COMPLETED = "completed", "Completed"
        ARCHIVED = "archived", "Archived"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        "organizations.Organization",
        on_delete=models.PROTECT,
        related_name="research_projects",
    )
    title = models.CharField(max_length=200)
    abstract = models.TextField(blank=True)
    research_question = models.TextField(blank=True)
    objectives = models.JSONField(default=list, blank=True)
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.PLANNING,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="sdix_research_projects_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at", "-created_at"]
        indexes = [
            models.Index(
                fields=["organization", "status", "updated_at"],
                name="projects_org_status_updated_idx",
            ),
        ]

    def __str__(self):
        return self.title

    def clean(self):
        if not isinstance(self.objectives, list):
            raise ValidationError({"objectives": "Objectives must be a list."})
        if len(self.objectives) > 30:
            raise ValidationError({"objectives": "A project can have at most 30 objectives."})
        if any(not isinstance(item, str) or len(item) > 500 for item in self.objectives):
            raise ValidationError({"objectives": "Each objective must be text of at most 500 characters."})


class ProjectDataset(models.Model):
    """Pins an exact immutable dataset version into a research project."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(
        ResearchProject,
        on_delete=models.PROTECT,
        related_name="dataset_links",
    )
    dataset_version = models.ForeignKey(
        "datasets.DatasetVersion",
        on_delete=models.PROTECT,
        related_name="research_project_links",
    )
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="sdix_project_dataset_links_created",
    )
    purpose = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["project", "dataset_version"],
                name="project_dataset_version_unique",
            ),
        ]
        indexes = [
            models.Index(fields=["project", "created_at"], name="project_dataset_created_idx"),
        ]

    def clean(self):
        if (
            self.project_id
            and self.dataset_version_id
            and self.project.organization_id
            != self.dataset_version.dataset.organization_id
        ):
            raise ValidationError(
                "A project can only reference dataset versions from its own organisation."
            )

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("Project dataset links are immutable; add a new link instead.")
        self.full_clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Project dataset links are retained for research traceability.")
