import hashlib
import uuid
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone
from apps.organizations.models import Organization,Membership

class APIKey(models.Model):
    id=models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False)
    organization=models.ForeignKey(Organization,on_delete=models.PROTECT,related_name='api_keys')
    user=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT,related_name='sdix_api_keys')
    name=models.CharField(max_length=120)
    prefix=models.CharField(max_length=24,unique=True)
    secret_hash=models.CharField(max_length=64)
    scopes=models.JSONField(default=list)
    expires_at=models.DateTimeField(null=True,blank=True)
    revoked_at=models.DateTimeField(null=True,blank=True)
    last_used_at=models.DateTimeField(null=True,blank=True)
    created_at=models.DateTimeField(auto_now_add=True)
    class Meta:
        ordering=['-created_at']
        indexes=[models.Index(fields=['organization','created_at'],name='apikey_org_created_idx')]
    @staticmethod
    def hash_secret(secret): return hashlib.sha256(secret.encode('utf-8')).hexdigest()

    @property
    def is_valid(self):
        return bool(
            self.user.is_active
            and not self.revoked_at
            and (not self.expires_at or self.expires_at > timezone.now())
            and Membership.objects.filter(
                organization=self.organization,
                user=self.user,
                is_active=True,
                role__in=[Membership.Role.OWNER, Membership.Role.ADMIN],
            ).exists()
        )
    def save(self,*args,**kwargs):
        if self._state.adding:
            if not Membership.objects.filter(organization=self.organization,user=self.user,is_active=True,role__in=[Membership.Role.OWNER,Membership.Role.ADMIN]).exists(): raise ValidationError('API keys may only be issued to active organisation owners/admins.')
        else:
            original=type(self).objects.filter(pk=self.pk).first()
            if not original: raise ValidationError('API key does not exist.')
            immutable=['organization_id','user_id','name','prefix','secret_hash','scopes','expires_at','created_at']
            if any(getattr(original,field)!=getattr(self,field) for field in immutable): raise ValidationError('API key attributes are immutable; revoke and replace the key.')
            if original.revoked_at and self.revoked_at!=original.revoked_at: raise ValidationError('Revocation is permanent.')
        super().save(*args,**kwargs)
    def delete(self,*args,**kwargs): raise ValidationError('API keys are retained for audit; revoke them instead.')
    def __str__(self): return f'{self.name} ({self.prefix})'
