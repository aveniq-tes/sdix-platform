import uuid
from django.db import migrations, models
import django.db.models.deletion
import apps.intake.storage

class Migration(migrations.Migration):
    initial = True
    dependencies = [('datasets','0001_initial')]
    operations = [
        migrations.CreateModel(
            name='Artifact',
            fields=[
                ('id',models.UUIDField(default=uuid.uuid4,editable=False,primary_key=True,serialize=False)),
                ('file',models.FileField(storage=apps.intake.storage.quarantine_storage,upload_to='pending/')),
                ('original_filename',models.CharField(max_length=255)),
                ('detected_format',models.CharField(max_length=16)),
                ('checksum_sha256',models.CharField(max_length=64)),
                ('byte_size',models.PositiveBigIntegerField()),
                ('state',models.CharField(choices=[('quarantined','Quarantined'),('scanning','Scanning'),('clean','Clean'),('rejected','Rejected'),('failed','Failed')],default='quarantined',max_length=16)),
                ('scanner_name',models.CharField(blank=True,max_length=80)),
                ('scanner_version',models.CharField(blank=True,max_length=80)),
                ('scan_details',models.JSONField(blank=True,default=dict)),
                ('created_at',models.DateTimeField(auto_now_add=True)),
                ('updated_at',models.DateTimeField(auto_now=True)),
                ('dataset_version',models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name='artifacts',to='datasets.datasetversion')),
            ],
            options={'ordering':['-created_at']},
        ),
        migrations.AddIndex(model_name='artifact',index=models.Index(fields=['state','created_at'],name='intake_state_created_idx')),
    ]
