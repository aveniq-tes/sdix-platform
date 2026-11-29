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

    def save(self, *args, **kwargs):
        if self._state.adding:
            self.full_clean()
            super().save(*args, **kwargs)
            return
        old = type(self).objects.filter(pk=self.pk).first()
        if old is None:
            raise ValidationError("Execution attempt does not exist.")
        immutable = ["execution_id", "attempt_number", "snapshot_sha256", "environment_sha256", "created_at"]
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
        if old.lease_token_sha256 and self.lease_token_sha256 != old.lease_token_sha256:
            raise ValidationError("Lease tokens cannot be replaced after issuance.")
        if old.executor_identity and self.executor_identity != old.executor_identity:
            raise ValidationError("An attempt cannot be reassigned after it has been claimed.")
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


class ExecutorCredential(models.Model):
    """A machine credential. Only its SHA-256 digest is stored; plaintext is issued once."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=120)
    prefix = models.CharField(max_length=24, unique=True)
    secret_sha256 = models.CharField(max_length=64, unique=True)
    enabled = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    @staticmethod
    def hash_secret(secret):
        return hashlib.sha256(secret.encode("utf-8")).hexdigest()

    @property
    def is_valid(self):
        return self.enabled and self.revoked_at is None

    @property
    def is_authenticated(self):
        """DRF treats a validated executor credential as an authenticated machine principal."""
        return self.is_valid

    @property
    def is_anonymous(self):
        return not self.is_authenticated

    def save(self, *args, **kwargs):
        if not self._state.adding:
            old = type(self).objects.filter(pk=self.pk).first()
            if old is None:
                raise ValidationError("Executor credential does not exist.")
            immutable = ["name", "prefix", "secret_sha256", "created_at"]
            if any(getattr(old, field) != getattr(self, field) for field in immutable):
                raise ValidationError("Executor credentials are immutable; issue a replacement.")
            if old.revoked_at and self.revoked_at != old.revoked_at:
                raise ValidationError("Credential revocation is permanent.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Executor credentials are retained; revoke them instead.")

    def __str__(self):
        return f"{self.name} ({self.prefix})"


def issue_executor_credential(name):
    """Return (credential record, plaintext token). Plaintext must never be stored or logged."""
    import secrets
    prefix = secrets.token_hex(8)
    secret = secrets.token_urlsafe(32)
    token = f"sdix-exec-{prefix}.{secret}"
    credential = ExecutorCredential.objects.create(
        name=name,
        prefix=prefix,
        secret_sha256=ExecutorCredential.hash_secret(token),
    )
    return credential, token
