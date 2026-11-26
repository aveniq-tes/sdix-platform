import uuid
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from apps.organizations.models import Organization

class Dataset(models.Model):
    class Status(models.TextChoices):
        DRAFT = 'draft', 'Draft'
        ACTIVE = 'active', 'Active'
        ARCHIVED = 'archived', 'Archived'
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT, related_name='datasets')
    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    tags = models.JSONField(default=list, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='sdix_datasets_created')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['organization','status'], name='datasets_org_status_idx'), models.Index(fields=['organization','created_at'], name='datasets_org_created_idx')]

class DatasetVersion(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    dataset = models.ForeignKey(Dataset, on_delete=models.PROTECT, related_name='versions')
    version_number = models.PositiveIntegerField()
    label = models.CharField(max_length=80, blank=True)
    description = models.TextField(blank=True)
    checksum_sha256 = models.CharField(max_length=64, blank=True)
    byte_size = models.PositiveBigIntegerField(null=True, blank=True)
    record_count = models.PositiveBigIntegerField(null=True, blank=True)
    schema_snapshot = models.JSONField(default=dict, blank=True)
    provenance_declaration = models.JSONField(default=dict, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='sdix_dataset_versions_created')
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        ordering = ['-version_number']
        constraints = [models.UniqueConstraint(fields=['dataset','version_number'], name='unique_dataset_version_number'), models.CheckConstraint(condition=models.Q(version_number__gte=1), name='dataset_version_positive')]
    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError('Dataset versions are immutable; create a new version.')
        if self.version_number < 1:
            raise ValidationError('Version number must be positive.')
        super().save(*args, **kwargs)
    def delete(self, *args, **kwargs):
        raise ValidationError('Dataset versions cannot be deleted.')
