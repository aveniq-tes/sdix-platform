import uuid
from django.conf import settings
from django.db import migrations,models
import django.db.models.deletion

class Migration(migrations.Migration):
 initial=True
 dependencies=[('organizations','0001_initial'),('datasets','0001_initial'),migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
 operations=[migrations.CreateModel(name='PassportSnapshot',fields=[
  ('id',models.UUIDField(default=uuid.uuid4,editable=False,primary_key=True,serialize=False)),
  ('revision',models.PositiveIntegerField()),('schema_version',models.CharField(default='sdix-passport-0.1',max_length=32)),
  ('visibility',models.CharField(choices=[('organization','Organisation restricted')],default='organization',max_length=16)),
  ('content',models.JSONField()),('checksum_sha256',models.CharField(max_length=64)),('created_at',models.DateTimeField(auto_now_add=True)),
  ('created_by',models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name='sdix_passports_created',to=settings.AUTH_USER_MODEL)),
  ('dataset_version',models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name='passport_snapshots',to='datasets.datasetversion')),
  ('organization',models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name='passport_snapshots',to='organizations.organization')),
 ],options={'ordering':['-revision']}),
 migrations.AddConstraint(model_name='passportsnapshot',constraint=models.UniqueConstraint(fields=('dataset_version','revision'),name='unique_passport_revision')),
 migrations.AddConstraint(model_name='passportsnapshot',constraint=models.CheckConstraint(condition=models.Q(revision__gte=1),name='passport_revision_positive')),
 migrations.AddIndex(model_name='passportsnapshot',index=models.Index(fields=['organization','created_at'],name='passport_org_created_idx')),
 ]
