import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class ResearchActivity(models.Model):
    """An immutable, attributable entry in a research project's history."""

    class ActivityType(models.TextChoices):
        PROTOCOL = "protocol", "Methodology / protocol"
        OBSERVATION = "observation", "Observation"
        EXPERIMENT = "experiment", "Experiment"
        DECISION = "decision", "Research decision"
        NOTE = "note", "Research note"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(
        "projects.ResearchProject",
        on_delete=models.PROTECT,
        related_name="activities",
    )
    activity_type = models.CharField(max_length=16, choices=ActivityType.choices)
    title = models.CharField(max_length=200)
    content = models.TextField(max_length=12000, blank=True)
    details = models.JSONField(default=dict, blank=True)
    occurred_at = models.DateTimeField()
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="sdix_research_activities",
    )
    dataset_version = models.ForeignKey(
        "datasets.DatasetVersion",
        on_delete=models.PROTECT,
        related_name="research_activities",
        null=True,
        blank=True,
    )
    inspection_run = models.ForeignKey(
        "inspection.InspectionRun",
        on_delete=models.PROTECT,
        related_name="research_activities",
        null=True,
        blank=True,
    )
    supersedes = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        related_name="corrections",
        null=True,
        blank=True,
    )
    recorded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["occurred_at", "recorded_at", "id"]
        indexes = [
            models.Index(
                fields=["project", "occurred_at"],
                name="activity_project_time_idx",
            ),
            models.Index(
                fields=["project", "activity_type", "recorded_at"],
                name="activity_project_type_idx",
            ),
        ]

    def __str__(self):
        return f"{self.get_activity_type_display()}: {self.title}"

    def clean(self):
        errors = {}
        if not isinstance(self.details, dict):
            errors["details"] = "Activity details must be a JSON object."

        if self.project_id and self.dataset_version_id:
            from apps.projects.models import ProjectDataset

            if not ProjectDataset.objects.filter(
                project_id=self.project_id,
                dataset_version_id=self.dataset_version_id,
            ).exists():
                errors["dataset_version"] = (
                    "Link the exact dataset version to this project before using it as evidence."
                )

        if self.project_id and self.inspection_run_id:
            run = self.inspection_run
            if run.organization_id != self.project.organization_id:
                errors["inspection_run"] = "Inspection run belongs to another organisation."
            if run.state != run.State.COMPLETED:
                errors["inspection_run"] = "Only completed inspection runs can be cited as evidence."
            if self.dataset_version_id and run.dataset_version_id != self.dataset_version_id:
                errors["inspection_run"] = "Inspection run and dataset version must match."
            if not self.dataset_version_id:
                errors["dataset_version"] = (
                    "A dataset version is required when linking an inspection run."
                )

        if self.supersedes_id:
            previous = self.supersedes
            if previous.project_id != self.project_id:
                errors["supersedes"] = "A correction must belong to the same project."
            if previous.activity_type != self.activity_type:
                errors["supersedes"] = "A correction must retain the original activity type."
            if previous.pk == self.pk:
                errors["supersedes"] = "An activity cannot supersede itself."

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError(
                "Research activities are immutable. Add a correction instead."
            )
        self.full_clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Research activities are retained for research traceability.")

from .snapshot_models import ReproducibilitySnapshot
