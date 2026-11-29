import hashlib
import json
import re
import uuid
from urllib.parse import urlparse

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


def _validate_json_object(value, field_name, max_bytes=32768, max_items=100):
    if not isinstance(value, dict):
        raise ValidationError({field_name: "Must be a JSON object."})
    if len(value) > max_items:
        raise ValidationError({field_name: f"Must contain no more than {max_items} top-level entries."})
    try:
        encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (TypeError, ValueError):
        raise ValidationError({field_name: "Must contain valid JSON values only."})
    if len(encoded) > max_bytes:
        raise ValidationError({field_name: f"Must be no larger than {max_bytes} bytes."})


class ExecutionEnvironment(models.Model):
    class Runtime(models.TextChoices):
        PYTHON = "python", "Python"
        R = "r", "R"
        CONTAINER = "container", "Container"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey("organizations.Organization", on_delete=models.PROTECT, related_name="execution_environments")
    name = models.CharField(max_length=120)
    version = models.PositiveIntegerField(default=1)
    description = models.TextField(blank=True, max_length=2000)
    runtime = models.CharField(max_length=16, choices=Runtime.choices)
    runtime_version = models.CharField(max_length=80)
    container_image = models.CharField(max_length=500, blank=True)
    container_image_digest = models.CharField(max_length=71, blank=True)
    source_repository_url = models.URLField(max_length=1000, blank=True)
    source_revision = models.CharField(max_length=64, blank=True)
    dependency_lock_uri = models.URLField(max_length=1000, blank=True)
    dependency_lock_sha256 = models.CharField(max_length=64, blank=True)
    dependencies = models.JSONField(default=dict, blank=True)
    hardware_profile = models.JSONField(default=dict, blank=True)
    environment_variable_names = models.JSONField(default=list, blank=True)
    profile_sha256 = models.CharField(max_length=64, editable=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="sdix_execution_environments_created")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name", "created_at"]
        constraints = [
            models.UniqueConstraint(fields=["organization", "name", "version"], name="exec_env_org_name_version_uniq"),
            models.CheckConstraint(condition=models.Q(version__gte=1), name="exec_env_version_positive"),
        ]

    def clean(self):
        errors = {}
        _validate_json_object(self.dependencies, "dependencies", max_bytes=32768)
        _validate_json_object(self.hardware_profile, "hardware_profile", max_bytes=8192, max_items=30)
        if not isinstance(self.environment_variable_names, list) or len(self.environment_variable_names) > 50:
            errors["environment_variable_names"] = "Provide a list of at most 50 variable names, never their values."
        elif any(not isinstance(item, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,127}", item) for item in self.environment_variable_names):
            errors["environment_variable_names"] = "Variable names must be valid environment-variable identifiers."
        if self.container_image_digest and not re.fullmatch(r"sha256:[0-9a-fA-F]{64}", self.container_image_digest):
            errors["container_image_digest"] = "Container image digest must use sha256:<64 hexadecimal characters>."
        if self.runtime == self.Runtime.CONTAINER and (not self.container_image or not self.container_image_digest):
            errors["container_image"] = "Container runtimes require an image and immutable SHA-256 digest."
        if bool(self.source_repository_url) != bool(self.source_revision):
            errors["source_revision"] = "A source repository URL and exact revision must be supplied together."
        if self.source_revision and not re.fullmatch(r"(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})", self.source_revision):
            errors["source_revision"] = "Source revision must be a full 40- or 64-character commit hash."
        for field in ("source_repository_url", "dependency_lock_uri"):
            value = getattr(self, field)
            if value:
                parsed = urlparse(value)
                if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
                    errors[field] = "References must use HTTPS without embedded credentials."
        if self.dependency_lock_uri and not self.dependency_lock_sha256:
            errors["dependency_lock_sha256"] = "A lockfile URI requires its SHA-256 checksum."
        if self.dependency_lock_sha256 and not re.fullmatch(r"[0-9a-fA-F]{64}", self.dependency_lock_sha256):
            errors["dependency_lock_sha256"] = "Lockfile checksum must be 64 hexadecimal characters."
        if errors:
            raise ValidationError(errors)

    def profile_manifest(self):
        return {
            "organization_id": str(self.organization_id),
            "name": self.name,
            "version": self.version,
            "description": self.description,
            "runtime": self.runtime,
            "runtime_version": self.runtime_version,
            "container_image": self.container_image,
            "container_image_digest": self.container_image_digest,
            "source_repository_url": self.source_repository_url,
            "source_revision": self.source_revision,
            "dependency_lock_uri": self.dependency_lock_uri,
            "dependency_lock_sha256": self.dependency_lock_sha256,
            "dependencies": self.dependencies,
            "hardware_profile": self.hardware_profile,
            "environment_variable_names": self.environment_variable_names,
        }

    def calculate_profile_sha256(self):
        payload = json.dumps(self.profile_manifest(), sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("Execution environments are immutable. Create a new environment version instead.")
        self.profile_sha256 = self.calculate_profile_sha256()
        self.full_clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Execution environments are retained for reproducibility.")

    def __str__(self):
        return f"{self.name} v{self.version} ({self.runtime} {self.runtime_version})"


class ResearchExecution(models.Model):
    class State(models.TextChoices):
        PLANNED = "planned", "Planned"
        QUEUED = "queued", "Queued"
        RUNNING = "running", "Running"
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"
        CANCELLING = "cancelling", "Cancelling"
        CANCELLED = "cancelled", "Cancelled"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey("projects.ResearchProject", on_delete=models.PROTECT, related_name="executions")
    snapshot = models.ForeignKey("research_activity.ReproducibilitySnapshot", on_delete=models.PROTECT, related_name="executions")
    environment = models.ForeignKey(ExecutionEnvironment, on_delete=models.PROTECT, related_name="executions")
    snapshot_sha256 = models.CharField(max_length=64)
    environment_sha256 = models.CharField(max_length=64)
    entrypoint = models.CharField(max_length=500)
    parameters = models.JSONField(default=dict, blank=True)
    state = models.CharField(max_length=16, choices=State.choices, default=State.PLANNED)
    output_manifest = models.JSONField(default=dict, blank=True)
    error_code = models.CharField(max_length=80, blank=True)
    executor_name = models.CharField(max_length=120, blank=True)
    executor_version = models.CharField(max_length=80, blank=True)
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="sdix_research_executions_requested")
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["project", "state", "created_at"], name="res_exec_proj_state_idx"),
        ]

    def clean(self):
        errors = {}
        if self.project_id and self.snapshot_id and self.snapshot.project_id != self.project_id:
            errors["snapshot"] = "Execution snapshot must belong to this research project."
        if self.project_id and self.environment_id and self.environment.organization_id != self.project.organization_id:
            errors["environment"] = "Execution environment must belong to the project's organisation."
        if self.snapshot_id and self.snapshot_sha256 != self.snapshot.manifest_sha256:
            errors["snapshot_sha256"] = "Execution must preserve the selected snapshot's exact checksum."
        if self.environment_id and self.environment_sha256 != self.environment.profile_sha256:
            errors["environment_sha256"] = "Execution must preserve the selected environment profile's exact checksum."
        if not isinstance(self.parameters, dict):
            errors["parameters"] = "Execution parameters must be a JSON object."
        else:
            try:
                _validate_json_object(self.parameters, "parameters", max_bytes=32768, max_items=100)
            except ValidationError as exc:
                errors.update(exc.message_dict)
        if not self.entrypoint or len(self.entrypoint) > 500:
            errors["entrypoint"] = "Provide an entrypoint of at most 500 characters."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self._state.adding:
            if self.environment_id:
                self.environment_sha256 = self.environment.profile_sha256
            self.full_clean()
        else:
            previous = type(self).objects.filter(pk=self.pk).first()
            if previous is None:
                raise ValidationError("Execution record not found.")
            immutable_fields = [
                "project_id", "snapshot_id", "environment_id", "snapshot_sha256", "environment_sha256",
                "entrypoint", "parameters", "requested_by_id", "created_at",
            ]
            if any(getattr(previous, field) != getattr(self, field) for field in immutable_fields):
                raise ValidationError("Execution inputs are immutable.")
            transitions = {
                self.State.PLANNED: {self.State.QUEUED, self.State.CANCELLED, self.State.FAILED},
                self.State.QUEUED: {self.State.RUNNING, self.State.CANCELLING, self.State.CANCELLED, self.State.FAILED},
                self.State.RUNNING: {self.State.QUEUED, self.State.SUCCEEDED, self.State.FAILED, self.State.CANCELLING, self.State.CANCELLED},
                self.State.CANCELLING: {self.State.CANCELLED, self.State.FAILED},
                self.State.SUCCEEDED: set(),
                self.State.FAILED: set(),
                self.State.CANCELLED: set(),
            }
            if previous.state != self.state and self.state not in transitions.get(previous.state, set()):
                raise ValidationError("Invalid research execution state transition.")
            if previous.state in {self.State.SUCCEEDED, self.State.FAILED, self.State.CANCELLED}:
                raise ValidationError("Completed execution records cannot be changed.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Research execution history is retained.")

    @staticmethod
    def digest_parameters(parameters):
        payload = json.dumps(parameters, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


from .attempt_models import ExecutionAttempt, ExecutionEvent, ExecutorCredential  # noqa: E402
