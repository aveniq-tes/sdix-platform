import uuid
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from apps.organizations.models import Organization


class AppendOnlyAuditQuerySet(models.QuerySet):
    def update(self, *args, **kwargs):
        raise ValidationError('Audit events are append-only.')

    def delete(self):
        raise ValidationError('Audit events cannot be deleted.')

class AuditEvent(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT, related_name='audit_events')
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='sdix_audit_events')
    event_type = models.CharField(max_length=100)
    target_type = models.CharField(max_length=80)
    target_id = models.CharField(max_length=80)
    correlation_id = models.CharField(max_length=128, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    objects = models.Manager.from_queryset(AppendOnlyAuditQuerySet)()
    class Meta:
        base_manager_name = "objects"
        ordering = ['-created_at']
        indexes = [models.Index(fields=['organization','created_at'], name='audit_org_created_idx'), models.Index(fields=['target_type','target_id'], name='audit_target_idx')]
    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError('Audit events are append-only.')
        super().save(*args, **kwargs)
    def delete(self, *args, **kwargs):
        raise ValidationError('Audit events cannot be deleted.')
