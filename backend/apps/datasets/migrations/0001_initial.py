import uuid
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion

class Migration(migrations.Migration):
    initial = True
    dependencies = [migrations.swappable_dependency(settings.AUTH_USER_MODEL),('organizations','0001_initial')]
    operations = [
     migrations.CreateModel(name='Dataset',fields=[('id',models.UUIDField(default=uuid.uuid4,editable=False,primary_key=True,serialize=False)),('name',models.CharField(max_length=200)),('description',models.TextField(blank=True)),('status',models.CharField(choices=[('draft','Draft'),('active','Active'),('archived','Archived')],default='draft',max_length=16)),('tags',models.JSONField(blank=True,default=list)),('created_at',models.DateTimeField(auto_now_add=True)),('updated_at',models.DateTimeField(auto_now=True)),('created_by',models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name='sdix_datasets_created',to=settings.AUTH_USER_MODEL)),('organization',models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name='datasets',to='organizations.organization'))],options={'ordering':['-created_at']}),
     migrations.CreateModel(name='DatasetVersion',fields=[('id',models.UUIDField(default=uuid.uuid4,editable=False,primary_key=True,serialize=False)),('version_number',models.PositiveIntegerField()),('label',models.CharField(blank=True,max_length=80)),('description',models.TextField(blank=True)),('checksum_sha256',models.CharField(blank=True,max_length=64)),('byte_size',models.PositiveBigIntegerField(blank=True,null=True)),('record_count',models.PositiveBigIntegerField(blank=True,null=True)),('schema_snapshot',models.JSONField(blank=True,default=dict)),('provenance_declaration',models.JSONField(blank=True,default=dict)),('created_at',models.DateTimeField(auto_now_add=True)),('created_by',models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name='sdix_dataset_versions_created',to=settings.AUTH_USER_MODEL)),('dataset',models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name='versions',to='datasets.dataset'))],options={'ordering':['-version_number']}),
     migrations.AddConstraint(model_name='datasetversion',constraint=models.UniqueConstraint(fields=('dataset','version_number'),name='unique_dataset_version_number')),
     migrations.AddConstraint(model_name='datasetversion',constraint=models.CheckConstraint(condition=models.Q(version_number__gte=1),name='dataset_version_positive')),
     migrations.AddIndex(model_name='dataset',index=models.Index(fields=['organization','status'],name='datasets_org_status_idx')),
     migrations.AddIndex(model_name='dataset',index=models.Index(fields=['organization','created_at'],name='datasets_org_created_idx')),
    ]
