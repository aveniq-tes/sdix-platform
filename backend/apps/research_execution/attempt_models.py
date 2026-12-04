import hashlib
import uuid

from django.core.exceptions import ValidationError
from django.db import models


class ExecutionAttempt(models.Model):
    class State(models.TextChoices):
        QUEUED = "queued", "Queued"
        CLAIMED = "claimed", "Claimed"
        RUNNING = "running", "Running"
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"
        CANCELLED = "cancelled", "Cancelled"
        LEASE_EXPIRED = "lease_expired", "Lease expired"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    execution = models.ForeignKey("research_execution.ResearchExecution", on_delete=models.PROTECT, related_name="attempts")
    attempt_number = models.PositiveIntegerField()
    state = models.CharField(max_length=20, choices=State.choices, default=State.QUEUED)
    snapshot_sha256 = models.CharField(max_length=64)
    environment_sha256 = models.CharField(max_length=64)
    policy_decision = models.ForeignKey(
        "policy.PolicyDecision",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="research_execution_attempts",
    )
    purpose = models.CharField(max_length=32, blank=True)
    executor_identity = models.CharField(max_length=160, blank=True)
    lease_token_sha256 = models.CharField(max_length=64, blank=True)
    lease_expires_at = models.DateTimeField(null=True, blank=True)
    heartbeat_at = models.DateTimeField(null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    output_manifest = models.JSONField(default=dict, blank=True)
    error_code = models.CharField(max_length=80, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["attempt_number"]
        constraints = [
            models.UniqueConstraint(fields=["execution", "attempt_number"], name="exec_attempt_number_uniq"),
            models.CheckConstraint(condition=models.Q(attempt_number__gte=1), name="exec_attempt_number_positive"),
        ]
        indexes = [models.Index(fields=["state", "lease_expires_at"], name="exec_attempt_lease_idx")]

    def clean(self):
        if self.execution_id:
            if self.snapshot_sha256 != self.execution.snapshot_sha256:
                raise ValidationError({"snapshot_sha256": "Attempt must use the execution's pinned snapshot."})
            if self.environment_sha256 != self.execution.environment_sha256:
                raise ValidationError({"environment_sha256": "Attempt must use the execution's pinned environment."})
            if self.policy_decision_id:
                if self.policy_decision.organization_id != self.execution.project.organization_id:
                    raise ValidationError({"policy_decision": "Attempt policy decision must belong to the project organisation."})
                if self.policy_decision.dataset_version_id not in {
                    link.dataset_version_id for link in self.execution.project.dataset_links.all()
                }:
                    raise ValidationError({"policy_decision": "Attempt policy decision must cover a linked dataset version."})
                if self.policy_decision.action != "research.execute":
                    raise ValidationError({"policy_decision": "Attempt policy decision must authorize research execution."})
                if self.purpose and self.policy_decision.purpose != self.purpose:
                    raise ValidationError({"policy_decision": "Attempt purpose must match the policy decision."})

    def save(self, *args, **kwargs):
        if self._state.adding:
            self.full_clean()
            super().save(*args, **kwargs)
            return
        old = type(self).objects.filter(pk=self.pk).first()
        if old is None:
            raise ValidationError("Execution attempt does not exist.")
        immutable = ["execution_id", "attempt_number", "snapshot_sha256", "environment_sha256", "policy_decision_id", "purpose", "created_at"]
        if any(getattr(old, field) != getattr(self, field) for field in immutable):
            raise ValidationError("Attempt identity and inputs are immutable.")
        transitions = {
            self.State.QUEUED: {self.State.CLAIMED, self.State.CANCELLED},
            self.State.CLAIMED: {self.State.RUNNING, self.State.CANCELLED, self.State.LEASE_EXPIRED, self.State.FAILED},
            self.State.RUNNING: {self.State.SUCCEEDED, self.State.FAILED, self.State.CANCELLED, self.State.LEASE_EXPIRED},
            self.State.LEASE_EXPIRED: set(),
            self.State.SUCCEEDED: set(),
            self.State.FAILED: set(),
            self.State.CANCELLED: set(),
        }
        if old.state != self.state and self.state not in transitions.get(old.state, set()):
            raise ValidationError("Invalid execution attempt state transition.")
        if old.state in {self.State.SUCCEEDED, self.State.FAILED, self.State.CANCELLED, self.State.LEASE_EXPIRED}:
            raise ValidationError("Terminal execution attempts cannot be modified.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Execution attempt history is retained.")

    @staticmethod
    def hash_lease_token(token):
        return hashlib.sha256(token.encode("utf-8")).hexdigest()


class ExecutionEvent(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    execution = models.ForeignKey("research_execution.ResearchExecution", on_delete=models.PROTECT, related_name="execution_events")
    attempt = models.ForeignKey(ExecutionAttempt, on_delete=models.PROTECT, null=True, blank=True, related_name="events")
    event_type = models.CharField(max_length=64)
    actor_type = models.CharField(max_length=20, choices=[("user", "User"), ("executor", "Executor"), ("system", "System")])
    actor_identity = models.CharField(max_length=160, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]
        indexes = [models.Index(fields=["execution", "created_at"], name="exec_event_exec_time_idx")]

    def clean(self):
        if self.attempt_id and self.execution_id and self.attempt.execution_id != self.execution_id:
            raise ValidationError({"attempt": "Event attempt must belong to the same execution."})
        if not isinstance(self.metadata, dict):
            raise ValidationError({"metadata": "Event metadata must be an object."})

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("Execution events are append-only.")
        self.full_clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Execution events are retained.")
