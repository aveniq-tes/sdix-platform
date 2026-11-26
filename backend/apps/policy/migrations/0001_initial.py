import uuid
from django.conf import settings
from django.db import migrations,models
import django.db.models.deletion
import django.utils.timezone

class Migration(migrations.Migration):
    initial=True
    dependencies=[('organizations','0001_initial'),('datasets','0001_initial'),('evidence','0001_initial'),migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations=[
        migrations.CreateModel(name='AccessGrant',fields=[
            ('id',models.UUIDField(default=uuid.uuid4,editable=False,primary_key=True,serialize=False)),
            ('action',models.CharField(choices=[('dataset.read','Read data'),('dataset.download','Download data'),('model.train','Train model'),('model.fine_tune','Fine-tune model'),('model.evaluate','Evaluate model'),('model.inference','Inference'),('dataset.publish','Publish data'),('dataset.redistribute','Redistribute data'),('dataset.external_share','Share externally'),('dataset.transform','Transform data')],max_length=32)),
            ('purpose',models.CharField(choices=[('internal_quality_review','Internal quality review'),('research_analysis','Research analysis'),('model_training','Model training'),('model_evaluation','Model evaluation'),('commercial_service','Commercial service'),('publication','Publication'),('redistribution','Redistribution')],max_length=32)),
            ('basis',models.TextField(max_length=2000)),('starts_at',models.DateTimeField(default=django.utils.timezone.now)),('expires_at',models.DateTimeField(blank=True,null=True)),('created_at',models.DateTimeField(auto_now_add=True)),
            ('dataset',models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name='access_grants',to='datasets.dataset')),
            ('dataset_version',models.ForeignKey(blank=True,null=True,on_delete=django.db.models.deletion.PROTECT,related_name='access_grants',to='datasets.datasetversion')),
            ('evidence_item',models.ForeignKey(blank=True,null=True,on_delete=django.db.models.deletion.PROTECT,related_name='access_grants',to='evidence.evidenceitem')),
            ('grantor',models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name='sdix_grants_issued',to=settings.AUTH_USER_MODEL)),
            ('organization',models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name='access_grants',to='organizations.organization')),
            ('subject_organization',models.ForeignKey(blank=True,null=True,on_delete=django.db.models.deletion.PROTECT,related_name='sdix_grants_received',to='organizations.organization')),
            ('subject_user',models.ForeignKey(blank=True,null=True,on_delete=django.db.models.deletion.PROTECT,related_name='sdix_grants_received',to=settings.AUTH_USER_MODEL)),
        ],options={'ordering':['-created_at']}),
        migrations.CreateModel(name='GrantEvent',fields=[
            ('id',models.UUIDField(default=uuid.uuid4,editable=False,primary_key=True,serialize=False)),
            ('event_type',models.CharField(choices=[('approved','Approved'),('rejected','Rejected'),('revoked','Revoked')],max_length=16)),
            ('reason',models.TextField(max_length=2000)),('created_at',models.DateTimeField(auto_now_add=True)),
            ('actor',models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name='sdix_grant_events',to=settings.AUTH_USER_MODEL)),
            ('grant',models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name='events',to='policy.accessgrant')),
        ],options={'ordering':['-created_at']}),
        migrations.CreateModel(name='PolicyDecision',fields=[
            ('id',models.UUIDField(default=uuid.uuid4,editable=False,primary_key=True,serialize=False)),
            ('action',models.CharField(max_length=32)),('purpose',models.CharField(max_length=32)),('allowed',models.BooleanField()),
            ('reason_code',models.CharField(max_length=64)),('policy_version',models.CharField(default='sdix-policy-0.1',max_length=32)),('correlation_id',models.CharField(blank=True,max_length=128)),('created_at',models.DateTimeField(auto_now_add=True)),
            ('dataset',models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name='policy_decisions',to='datasets.dataset')),
            ('dataset_version',models.ForeignKey(blank=True,null=True,on_delete=django.db.models.deletion.PROTECT,related_name='policy_decisions',to='datasets.datasetversion')),
            ('matched_grant',models.ForeignKey(blank=True,null=True,on_delete=django.db.models.deletion.PROTECT,related_name='decisions',to='policy.accessgrant')),
            ('organization',models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name='policy_decisions',to='organizations.organization')),
            ('subject',models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name='sdix_policy_decisions',to=settings.AUTH_USER_MODEL)),
        ],options={'ordering':['-created_at']}),
        migrations.AddConstraint(model_name='accessgrant',constraint=models.CheckConstraint(condition=(models.Q(subject_user__isnull=False,subject_organization__isnull=True)|models.Q(subject_user__isnull=True,subject_organization__isnull=False)),name='grant_exactly_one_subject')),
        migrations.AddConstraint(model_name='accessgrant',constraint=models.CheckConstraint(condition=models.Q(expires_at__isnull=True)|models.Q(expires_at__gt=models.F('starts_at')),name='grant_expiry_after_start')),
        migrations.AddIndex(model_name='accessgrant',index=models.Index(fields=['organization','dataset','action','purpose'],name='grant_scope_idx')),
        migrations.AddIndex(model_name='policydecision',index=models.Index(fields=['organization','created_at'],name='policy_org_created_idx')),
        migrations.AddIndex(model_name='policydecision',index=models.Index(fields=['dataset','action','purpose'],name='policy_eval_idx')),
    ]
