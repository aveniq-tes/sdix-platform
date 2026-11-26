import uuid
from django.conf import settings
from django.db import migrations,models
import django.db.models.deletion

class Migration(migrations.Migration):
 initial=True
 dependencies=[('organizations','0001_initial'),migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
 operations=[migrations.CreateModel(name='APIKey',fields=[
  ('id',models.UUIDField(default=uuid.uuid4,editable=False,primary_key=True,serialize=False)),
  ('name',models.CharField(max_length=120)),('prefix',models.CharField(max_length=24,unique=True)),
  ('secret_hash',models.CharField(max_length=64)),('scopes',models.JSONField(blank=True,default=list)),
  ('expires_at',models.DateTimeField(blank=True,null=True)),('revoked_at',models.DateTimeField(blank=True,null=True)),
  ('last_used_at',models.DateTimeField(blank=True,null=True)),('created_at',models.DateTimeField(auto_now_add=True)),
  ('organization',models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name='api_keys',to='organizations.organization')),
  ('user',models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name='sdix_api_keys',to=settings.AUTH_USER_MODEL)),
 ],options={'ordering':['-created_at']}),
 migrations.AddIndex(model_name='apikey',index=models.Index(fields=['organization','created_at'],name='apikey_org_created_idx')),
 ]
