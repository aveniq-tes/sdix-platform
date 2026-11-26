import uuid
from decimal import Decimal
from django.conf import settings
from django.db import migrations,models
import django.db.models.deletion

class Migration(migrations.Migration):
    initial=True
    dependencies=[('organizations','0001_initial'),('datasets','0001_initial'),migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations=[
        migrations.CreateModel(name='Claim',fields=[
            ('id',models.UUIDField(default=uuid.uuid4,editable=False,primary_key=True,serialize=False)),
            ('category',models.CharField(choices=[('origin','Origin/source'),('collection','Collection method'),('environment','Collection environment'),('rights','Rights/licence'),('consent','Consent'),('transformation','Transformation history'),('quality','Quality'),('representativeness','Representativeness'),('limitation','Limitation'),('other','Other')],max_length=24)),
            ('statement',models.TextField(max_length=3000)),('created_at',models.DateTimeField(auto_now_add=True)),
            ('created_by',models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name='sdix_claims_created',to=settings.AUTH_USER_MODEL)),
            ('dataset',models.ForeignKey(blank=True,null=True,on_delete=django.db.models.deletion.PROTECT,related_name='claims',to='datasets.dataset')),
            ('dataset_version',models.ForeignKey(blank=True,null=True,on_delete=django.db.models.deletion.PROTECT,related_name='claims',to='datasets.datasetversion')),
            ('organization',models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name='claims',to='organizations.organization')),
        ],options={'ordering':['-created_at']}),
        migrations.CreateModel(name='EvidenceItem',fields=[
            ('id',models.UUIDField(default=uuid.uuid4,editable=False,primary_key=True,serialize=False)),
            ('kind',models.CharField(choices=[('declaration','Contributor declaration'),('protocol','Collection protocol'),('external_reference','External reference'),('agreement_reference','Agreement reference'),('consent_reference','Consent reference'),('log','Collection log'),('inspection','Inspection result'),('review_note','Review note'),('other','Other')],max_length=24)),
            ('title',models.CharField(max_length=240)),('description',models.TextField(blank=True,max_length=5000)),
            ('source_uri',models.URLField(blank=True,max_length=2000)),('checksum_sha256',models.CharField(blank=True,max_length=64)),
            ('metadata',models.JSONField(blank=True,default=dict)),('created_at',models.DateTimeField(auto_now_add=True)),
            ('created_by',models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name='sdix_evidence_created',to=settings.AUTH_USER_MODEL)),
            ('dataset',models.ForeignKey(blank=True,null=True,on_delete=django.db.models.deletion.PROTECT,related_name='evidence_items',to='datasets.dataset')),
            ('dataset_version',models.ForeignKey(blank=True,null=True,on_delete=django.db.models.deletion.PROTECT,related_name='evidence_items',to='datasets.datasetversion')),
            ('organization',models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name='evidence_items',to='organizations.organization')),
        ],options={'ordering':['-created_at']}),
        migrations.CreateModel(name='ClaimEvidenceLink',fields=[
            ('id',models.UUIDField(default=uuid.uuid4,editable=False,primary_key=True,serialize=False)),
            ('relation',models.CharField(choices=[('supports','Supports'),('contradicts','Contradicts'),('context','Context')],max_length=16)),
            ('note',models.CharField(blank=True,max_length=1000)),('created_at',models.DateTimeField(auto_now_add=True)),
            ('claim',models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name='evidence_links',to='evidence.claim')),
            ('created_by',models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name='sdix_claim_evidence_links_created',to=settings.AUTH_USER_MODEL)),
            ('evidence',models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name='claim_links',to='evidence.evidenceitem')),
        ]),
        migrations.CreateModel(name='ClaimAssessment',fields=[
            ('id',models.UUIDField(default=uuid.uuid4,editable=False,primary_key=True,serialize=False)),
            ('status',models.CharField(choices=[('submitted','Submitted'),('corroborated','Corroborated'),('verified','Verified'),('disputed','Disputed'),('rejected','Rejected'),('expired','Expired'),('superseded','Superseded')],max_length=16)),
            ('method',models.CharField(choices=[('human_review','Human review'),('automated_analysis','Automated analysis'),('external_validation','External validation')],max_length=24)),
            ('rationale',models.TextField(max_length=5000)),('confidence',models.DecimalField(blank=True,decimal_places=3,max_digits=4,null=True)),
            ('created_at',models.DateTimeField(auto_now_add=True)),
            ('claim',models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name='assessments',to='evidence.claim')),
            ('reviewer',models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name='sdix_claim_assessments',to=settings.AUTH_USER_MODEL)),
        ],options={'ordering':['-created_at']}),
        migrations.AddIndex(model_name='claim',index=models.Index(fields=['organization','created_at'],name='claims_org_created_idx')),
        migrations.AddIndex(model_name='evidenceitem',index=models.Index(fields=['organization','created_at'],name='evidence_org_created_idx')),
        migrations.AddConstraint(model_name='claimevidencelink',constraint=models.UniqueConstraint(fields=('claim','evidence','relation'),name='unique_claim_evidence_relation')),
        migrations.AddConstraint(model_name='claimassessment',constraint=models.CheckConstraint(condition=models.Q(confidence__isnull=True)|models.Q(confidence__gte=Decimal('0.000'),confidence__lte=Decimal('1.000')),name='claim_assessment_confidence_range')),
    ]
