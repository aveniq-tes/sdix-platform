import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models.signals import pre_save
from django.dispatch import receiver


class AppendOnlyQuerySet(models.QuerySet):
    """QuerySet that refuses updates and deletes for append-only audit rows."""

    def update(self, *args, **kwargs):
        raise ValidationError("Mini admin audit logs are append-only.")

    def delete(self):
        raise ValidationError("Mini admin audit logs cannot be deleted.")


class MiniAdminIdentity(models.Model):
    """Binds an existing user account to a verified Google identity.

    The mini admin never creates users. This record only stores the Google
    subject that has been explicitly linked to an existing, pre-authorized
    account.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="mini_admin_identity",
    )
    google_subject = models.CharField(max_length=255, unique=True)
    email = models.EmailField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "mini admin Google identity"
        verbose_name_plural = "mini admin Google identities"

    def __str__(self):
        return f"{self.email} -> {self.user_id}"


class AdminMFADevice(models.Model):
    class State(models.TextChoices):
        PENDING = "pending", "Pending confirmation"
        CONFIRMED = "confirmed", "Confirmed"
        DISABLED = "disabled", "Disabled"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="admin_mfa_device",
    )
    encrypted_secret = models.BinaryField()
    state = models.CharField(
        max_length=16,
        choices=State.choices,
        default=State.PENDING,
        db_index=True,
    )
    confirmed_at = models.DateTimeField(null=True, blank=True)
    last_accepted_timestep = models.PositiveBigIntegerField(null=True, blank=True)
    credential_version = models.PositiveBigIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Administrative MFA for user {self.user_id} ({self.state})"


class AdminMFARecoveryCode(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    device = models.ForeignKey(
        AdminMFADevice,
        on_delete=models.CASCADE,
        related_name="recovery_codes",
    )
    code_digest = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)
    consumed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["device", "code_digest"],
                name="mini_admin_mfa_device_digest_uniq",
            )
        ]
        indexes = [
            models.Index(
                fields=["device", "consumed_at"],
                name="mini_admin_mfa_recovery_idx",
            )
        ]

    def __str__(self):
        return f"Recovery code for administrative MFA device {self.device_id}"


class MiniAdminAuditLog(models.Model):
    """Append-only record of sensitive mini admin and authentication actions."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="mini_admin_audit_logs",
    )
    event_type = models.CharField(max_length=64)
    target_type = models.CharField(max_length=64, blank=True)
    target_id = models.CharField(max_length=64, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=255, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    objects = models.Manager.from_queryset(AppendOnlyQuerySet)()

    class Meta:
        base_manager_name = "objects"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["event_type", "created_at"], name="mini_audit_event_idx"),
            models.Index(fields=["target_type", "target_id"], name="mini_audit_target_idx"),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("Mini admin audit logs are append-only.")
        super().save(*args, **kwargs)

    def save_base(self, raw=False, *args, **kwargs):
        if raw:
            raise ValidationError(
                "Raw fixture persistence is prohibited for mini admin audit logs."
            )
        return super().save_base(raw=raw, *args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Mini admin audit logs cannot be deleted.")

    def __str__(self):
        return f"{self.event_type} at {self.created_at:%Y-%m-%d %H:%M:%S}"


@receiver(
    pre_save,
    sender=MiniAdminAuditLog,
    dispatch_uid="mini_admin.reject_raw_audit_fixture",
)
def _reject_raw_audit_fixture(sender, instance, raw, **kwargs):
    if raw:
        raise ValidationError(
            "Raw fixture persistence is prohibited for mini admin audit logs."
        )


