import uuid
from django.conf import settings
from django.core.exceptions import ValidationError
import hashlib
import json
from django.db import models
from apps.organizations.models import Organization

class PassportSnapshot(models.Model):
    class Visibility(models.TextChoices):
        ORGANIZATION='organization','Organisation restricted'
    id=models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False)
    organization=models.ForeignKey(Organization,on_delete=models.PROTECT,related_name='passport_snapshots')
    dataset_version=models.ForeignKey('datasets.DatasetVersion',on_delete=models.PROTECT,related_name='passport_snapshots')
    revision=models.PositiveIntegerField()
    schema_version=models.CharField(max_length=32,default='sdix-passport-0.1')
    visibility=models.CharField(max_length=16,choices=Visibility.choices,default=Visibility.ORGANIZATION)
    content=models.JSONField()
    checksum_sha256=models.CharField(max_length=64)
    created_by=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT,related_name='sdix_passports_created')
    created_at=models.DateTimeField(auto_now_add=True)
    class Meta:
        ordering=['-revision']
        constraints=[
            models.UniqueConstraint(fields=['dataset_version','revision'],name='unique_passport_revision'),
            models.CheckConstraint(condition=models.Q(revision__gte=1),name='passport_revision_positive'),
        ]
        indexes=[models.Index(fields=['organization','created_at'],name='passport_org_created_idx')]
    def save(self,*args,**kwargs):
        if not self._state.adding:
            raise ValidationError('Passport snapshots are immutable.')
        if self.dataset_version.dataset.organization_id!=self.organization_id:
            raise ValidationError('Passport must belong to the dataset organisation.')
        canonical=json.dumps(self.content,sort_keys=True,separators=(',',':'),ensure_ascii=False,default=str)
        expected=hashlib.sha256(canonical.encode('utf-8')).hexdigest()
        if self.checksum_sha256!=expected:
            raise ValidationError('Passport checksum does not match content.')
        super().save(*args,**kwargs)
    def delete(self,*args,**kwargs):
        raise ValidationError('Passport snapshots are retained.')
