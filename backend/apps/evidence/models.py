import uuid
from decimal import Decimal
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from urllib.parse import urlparse
from apps.organizations.models import Organization, Membership

class Claim(models.Model):
    class Category(models.TextChoices):
        ORIGIN = 'origin', 'Origin/source'
        COLLECTION = 'collection', 'Collection method'
        ENVIRONMENT = 'environment', 'Collection environment'
        RIGHTS = 'rights', 'Rights/licence'
        CONSENT = 'consent', 'Consent'
        TRANSFORMATION = 'transformation', 'Transformation history'
        QUALITY = 'quality', 'Quality'
        REPRESENTATIVENESS = 'representativeness', 'Representativeness'
        LIMITATION = 'limitation', 'Limitation'
        OTHER = 'other', 'Other'
    id=models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False)
    organization=models.ForeignKey(Organization,on_delete=models.PROTECT,related_name='claims')
    dataset=models.ForeignKey('datasets.Dataset',on_delete=models.PROTECT,null=True,blank=True,related_name='claims')
    dataset_version=models.ForeignKey('datasets.DatasetVersion',on_delete=models.PROTECT,null=True,blank=True,related_name='claims')
    category=models.CharField(max_length=24,choices=Category.choices)
    statement=models.TextField(max_length=3000)
    created_by=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT,related_name='sdix_claims_created')
    created_at=models.DateTimeField(auto_now_add=True)
    class Meta:
        ordering=['-created_at']
        indexes=[models.Index(fields=['organization','created_at'],name='claims_org_created_idx')]
    def save(self,*args,**kwargs):
        if not self._state.adding: raise ValidationError('Claims are immutable; submit a new claim or assessment.')
        if self.dataset and self.dataset.organization_id!=self.organization_id: raise ValidationError('Claim dataset must belong to the claim organisation.')
        if self.dataset_version and (not self.dataset or self.dataset_version.dataset_id!=self.dataset_id): raise ValidationError('Claim version must belong to its dataset.')
        super().save(*args,**kwargs)
    def delete(self,*args,**kwargs): raise ValidationError('Claims are retained; use superseding claims instead.')
    @property
    def current_status(self):
        latest=self.assessments.order_by('-created_at','-id').first()
        return latest.status if latest else 'submitted'

class EvidenceItem(models.Model):
    class Kind(models.TextChoices):
        DECLARATION='declaration','Contributor declaration'
        PROTOCOL='protocol','Collection protocol'
        EXTERNAL_REFERENCE='external_reference','External reference'
        AGREEMENT_REFERENCE='agreement_reference','Agreement reference'
        CONSENT_REFERENCE='consent_reference','Consent reference'
        LOG='log','Collection log'
        INSPECTION='inspection','Inspection result'
        REVIEW_NOTE='review_note','Review note'
        OTHER='other','Other'
    id=models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False)
    organization=models.ForeignKey(Organization,on_delete=models.PROTECT,related_name='evidence_items')
    dataset=models.ForeignKey('datasets.Dataset',on_delete=models.PROTECT,null=True,blank=True,related_name='evidence_items')
    dataset_version=models.ForeignKey('datasets.DatasetVersion',on_delete=models.PROTECT,null=True,blank=True,related_name='evidence_items')
    kind=models.CharField(max_length=24,choices=Kind.choices)
    title=models.CharField(max_length=240)
    description=models.TextField(blank=True,max_length=5000)
    source_uri=models.URLField(blank=True,max_length=2000)
    checksum_sha256=models.CharField(max_length=64,blank=True)
    metadata=models.JSONField(default=dict,blank=True)
    created_by=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT,related_name='sdix_evidence_created')
    created_at=models.DateTimeField(auto_now_add=True)
    class Meta:
        ordering=['-created_at']
        indexes=[models.Index(fields=['organization','created_at'],name='evidence_org_created_idx')]
    def save(self,*args,**kwargs):
        if not self._state.adding: raise ValidationError('Evidence items are immutable; add a new evidence record.')
        if self.dataset and self.dataset.organization_id!=self.organization_id: raise ValidationError('Evidence dataset must belong to its organisation.')
        if self.dataset_version and (not self.dataset or self.dataset_version.dataset_id!=self.dataset_id): raise ValidationError('Evidence version must belong to its dataset.')
        if self.checksum_sha256 and (len(self.checksum_sha256)!=64 or any(c not in '0123456789abcdefABCDEF' for c in self.checksum_sha256)): raise ValidationError('Invalid SHA-256 checksum.')
        if self.source_uri:
            parsed=urlparse(self.source_uri)
            if parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password: raise ValidationError('Evidence references must use HTTPS without embedded credentials.')
        super().save(*args,**kwargs)
    def delete(self,*args,**kwargs): raise ValidationError('Evidence items are retained.')

class ClaimEvidenceLink(models.Model):
    class Relation(models.TextChoices):
        SUPPORTS='supports','Supports'
        CONTRADICTS='contradicts','Contradicts'
        CONTEXT='context','Context'
    id=models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False)
    claim=models.ForeignKey(Claim,on_delete=models.PROTECT,related_name='evidence_links')
    evidence=models.ForeignKey(EvidenceItem,on_delete=models.PROTECT,related_name='claim_links')
    relation=models.CharField(max_length=16,choices=Relation.choices)
    note=models.CharField(max_length=1000,blank=True)
    created_by=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT,related_name='sdix_claim_evidence_links_created')
    created_at=models.DateTimeField(auto_now_add=True)
    class Meta:
        constraints=[models.UniqueConstraint(fields=['claim','evidence','relation'],name='unique_claim_evidence_relation')]
    def save(self,*args,**kwargs):
        if not self._state.adding: raise ValidationError('Claim-evidence links are immutable.')
        claim=self.claim; evidence=self.evidence
        if claim.organization_id!=evidence.organization_id: raise ValidationError('Evidence and claim must share an organisation.')
        if claim.dataset_id and evidence.dataset_id and claim.dataset_id!=evidence.dataset_id: raise ValidationError('Evidence belongs to a different dataset.')
        if claim.dataset_version_id and evidence.dataset_version_id and claim.dataset_version_id!=evidence.dataset_version_id: raise ValidationError('Evidence belongs to a different dataset version.')
        super().save(*args,**kwargs)
    def delete(self,*args,**kwargs): raise ValidationError('Claim-evidence links are immutable.')

class ClaimAssessment(models.Model):
    class Status(models.TextChoices):
        SUBMITTED='submitted','Submitted'
        CORROBORATED='corroborated','Corroborated'
        VERIFIED='verified','Verified'
        DISPUTED='disputed','Disputed'
        REJECTED='rejected','Rejected'
        EXPIRED='expired','Expired'
        SUPERSEDED='superseded','Superseded'
    class Method(models.TextChoices):
        HUMAN='human_review','Human review'
        AUTOMATED='automated_analysis','Automated analysis'
        EXTERNAL='external_validation','External validation'
    id=models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False)
    claim=models.ForeignKey(Claim,on_delete=models.PROTECT,related_name='assessments')
    status=models.CharField(max_length=16,choices=Status.choices)
    method=models.CharField(max_length=24,choices=Method.choices)
    rationale=models.TextField(max_length=5000)
    confidence=models.DecimalField(max_digits=4,decimal_places=3,null=True,blank=True)
    reviewer=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT,related_name='sdix_claim_assessments')
    created_at=models.DateTimeField(auto_now_add=True)
    class Meta:
        ordering=['-created_at']
        constraints=[models.CheckConstraint(condition=Q(confidence__isnull=True)|Q(confidence__gte=Decimal('0.000'),confidence__lte=Decimal('1.000')),name='claim_assessment_confidence_range')]
    def save(self,*args,**kwargs):
        if not self._state.adding: raise ValidationError('Assessments are append-only; submit a new assessment.')
        if self.status==self.Status.VERIFIED:
            if self.method!=self.Method.HUMAN: raise ValidationError('Automated assessments cannot verify claims.')
            if not self.reviewer_id or self.reviewer_id==self.claim.created_by_id: raise ValidationError('Claim declarants cannot verify their own claims.')
            if not self.claim.evidence_links.exists(): raise ValidationError('Claims require linked evidence before verification.')
            reviewer_membership=Membership.objects.filter(organization=self.claim.organization,user_id=self.reviewer_id,is_active=True,role__in=[Membership.Role.OWNER,Membership.Role.ADMIN,Membership.Role.AUDITOR]).exists()
            if not reviewer_membership: raise ValidationError('Verification requires an authorised organisation reviewer.')
        super().save(*args,**kwargs)
    def delete(self,*args,**kwargs): raise ValidationError('Assessments are append-only.')
