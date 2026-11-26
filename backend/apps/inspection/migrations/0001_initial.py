import uuid
from django.conf import settings
from django.db import migrations,models
import django.db.models.deletion

class Migration(migrations.Migration):
    initial=True
    dependencies=[('organizations','0001_initial'),('datasets','0001_initial'),('intake','0001_initial'),migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations=[
        migrations.CreateModel(name='InspectionRun',fields=[
            ('id',models.UUIDField(default=uuid.uuid4,editable=False,primary_key=True,serialize=False)),
            ('state',models.CharField(choices=[('queued','Queued'),('running','Running'),('completed','Completed'),('failed','Failed'),('cancelled','Cancelled')],default='queued',max_length=16)),
            ('inspector_name',models.CharField(blank=True,max_length=80)),('inspector_version',models.CharField(blank=True,max_length=80)),
            ('config',models.JSONField(blank=True,default=dict)),('summary',models.JSONField(blank=True,default=dict)),('error_code',models.CharField(blank=True,max_length=80)),
            ('created_at',models.DateTimeField(auto_now_add=True)),('started_at',models.DateTimeField(blank=True,null=True)),('finished_at',models.DateTimeField(blank=True,null=True)),
            ('artifact',models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name='inspection_runs',to='intake.artifact')),
            ('dataset_version',models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name='inspection_runs',to='datasets.datasetversion')),
            ('organization',models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name='inspection_runs',to='organizations.organization')),
            ('requested_by',models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name='sdix_inspection_runs',to=settings.AUTH_USER_MODEL)),
        ],options={'ordering':['-created_at']}),
        migrations.CreateModel(name='Finding',fields=[
            ('id',models.UUIDField(default=uuid.uuid4,editable=False,primary_key=True,serialize=False)),
            ('code',models.CharField(max_length=80)),('category',models.CharField(max_length=40)),
            ('severity',models.CharField(choices=[('info','Info'),('low','Low'),('medium','Medium'),('high','High'),('critical','Critical')],max_length=12)),
            ('title',models.CharField(max_length=240)),('description',models.TextField(max_length=3000)),('recommendation',models.TextField(blank=True,max_length=2000)),
            ('locator',models.JSONField(blank=True,default=dict)),('confidence',models.DecimalField(blank=True,decimal_places=3,max_digits=4,null=True)),('created_at',models.DateTimeField(auto_now_add=True)),
            ('run',models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name='findings',to='inspection.inspectionrun')),
        ],options={'ordering':['severity','created_at']}),
        migrations.CreateModel(name='FindingReview',fields=[
            ('id',models.UUIDField(default=uuid.uuid4,editable=False,primary_key=True,serialize=False)),
            ('status',models.CharField(choices=[('acknowledged','Acknowledged'),('resolved','Resolved'),('false_positive','False positive'),('open','Open')],max_length=16)),
            ('rationale',models.TextField(max_length=3000)),('created_at',models.DateTimeField(auto_now_add=True)),
            ('finding',models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name='reviews',to='inspection.finding')),
            ('reviewer',models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name='sdix_finding_reviews',to=settings.AUTH_USER_MODEL)),
        ],options={'ordering':['-created_at']}),
        migrations.AddIndex(model_name='inspectionrun',index=models.Index(fields=['organization','created_at'],name='inspect_org_created_idx')),
        migrations.AddIndex(model_name='inspectionrun',index=models.Index(fields=['state','created_at'],name='inspect_state_created_idx')),
        migrations.AddIndex(model_name='finding',index=models.Index(fields=['run','severity'],name='finding_run_severity_idx')),
    ]
