from urllib.parse import urlparse
from rest_framework import serializers
from config.fields import BoundedJSONField
from apps.datasets.models import Dataset,DatasetVersion
from .models import Claim,ClaimAssessment,ClaimEvidenceLink,EvidenceItem

class ClaimSerializer(serializers.ModelSerializer):
    organization_id=serializers.UUIDField(read_only=True)
    created_by=serializers.CharField(source='created_by.username',read_only=True)
    current_status=serializers.CharField(read_only=True)
    dataset=serializers.PrimaryKeyRelatedField(queryset=Dataset.objects.all(),required=False,allow_null=True)
    dataset_version=serializers.PrimaryKeyRelatedField(queryset=DatasetVersion.objects.all(),required=False,allow_null=True)
    class Meta:
        model=Claim
        fields=['id','organization_id','dataset','dataset_version','category','statement','created_by','created_at','current_status']
        read_only_fields=['id','organization_id','created_by','created_at','current_status']
    def validate(self,data):
        org=self.context['organization']
        dataset=data.get('dataset')
        version=data.get('dataset_version')
        if dataset and dataset.organization_id!=org.pk: raise serializers.ValidationError({'dataset':'Dataset belongs to another organisation.'})
        if version and (not dataset or version.dataset_id!=dataset.pk): raise serializers.ValidationError({'dataset_version':'Version must belong to the selected dataset.'})
        return data
    def create(self,validated_data):
        validated_data['organization']=self.context['organization']
        validated_data['created_by']=self.context['request'].user
        return super().create(validated_data)

class EvidenceItemSerializer(serializers.ModelSerializer):
    created_by=serializers.CharField(source='created_by.username',read_only=True)
    dataset=serializers.PrimaryKeyRelatedField(queryset=Dataset.objects.all(),required=False,allow_null=True)
    dataset_version=serializers.PrimaryKeyRelatedField(queryset=DatasetVersion.objects.all(),required=False,allow_null=True)
    relation=serializers.ChoiceField(choices=ClaimEvidenceLink.Relation.choices,write_only=True,default=ClaimEvidenceLink.Relation.CONTEXT)
    link_note=serializers.CharField(max_length=1000,write_only=True,required=False,allow_blank=True)
    metadata=BoundedJSONField(
        max_bytes=4000,
        max_nodes=256,
        max_depth=6,
        max_container_items=30,
        max_string_length=2000,
        required=False,
        default=dict,
        require_object=True,
    )
    class Meta:
        model=EvidenceItem
        fields=['id','dataset','dataset_version','kind','title','description','source_uri','checksum_sha256','metadata','created_by','created_at','relation','link_note']
        read_only_fields=['id','created_by','created_at']
    def validate_checksum_sha256(self,value):
        if value and (len(value)!=64 or any(c not in '0123456789abcdefABCDEF' for c in value)):
            raise serializers.ValidationError('Expected a 64-character SHA-256 hexadecimal digest.')
        return value.lower()
    def validate(self,data):
        claim=self.context['claim']
        dataset=data.get('dataset') or claim.dataset
        version=data.get('dataset_version') or claim.dataset_version
        if dataset and dataset.organization_id!=claim.organization_id: raise serializers.ValidationError({'dataset':'Dataset belongs to another organisation.'})
        if version and (not dataset or version.dataset_id!=dataset.pk): raise serializers.ValidationError({'dataset_version':'Version must belong to the selected dataset.'})
        if claim.dataset and dataset and dataset.pk!=claim.dataset_id: raise serializers.ValidationError({'dataset':'Evidence must match the claim dataset.'})
        if claim.dataset_version and version and version.pk!=claim.dataset_version_id: raise serializers.ValidationError({'dataset_version':'Evidence must match the claim version.'})
        uri=data.get('source_uri','')
        if uri:
            parsed=urlparse(uri)
            if parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password: raise serializers.ValidationError({'source_uri':'Only HTTPS references without embedded credentials are accepted.'})
        checksum=data.get('checksum_sha256','')
        if checksum and (len(checksum)!=64 or any(c not in '0123456789abcdefABCDEF' for c in checksum)): raise serializers.ValidationError({'checksum_sha256':'Expected a 64-character SHA-256 hex digest.'})
        metadata=data.get('metadata',{})
        if not isinstance(metadata,dict): raise serializers.ValidationError({'metadata':'Metadata must be a JSON object.'})
        if len(str(metadata))>4000 or len(metadata)>30: raise serializers.ValidationError({'metadata':'Metadata is limited to 4 KB and 30 keys.'})
        data['dataset_version']=version
        data['dataset']=dataset
        return data
    def create(self,validated_data):
        request=self.context['request']; claim=self.context['claim']
        relation=validated_data.pop('relation',ClaimEvidenceLink.Relation.CONTEXT)
        note=validated_data.pop('link_note','')
        validated_data['organization']=claim.organization
        validated_data['created_by']=request.user
        evidence=EvidenceItem.objects.create(**validated_data)
        ClaimEvidenceLink.objects.create(claim=claim,evidence=evidence,relation=relation,note=note,created_by=request.user)
        return evidence

class ClaimEvidenceLinkSerializer(serializers.ModelSerializer):
    evidence=EvidenceItemSerializer(read_only=True)
    created_by=serializers.CharField(source='created_by.username',read_only=True)
    class Meta:
        model=ClaimEvidenceLink
        fields=['id','evidence','relation','note','created_by','created_at']
        read_only_fields=fields

class ClaimAssessmentSerializer(serializers.ModelSerializer):
    reviewer=serializers.CharField(source='reviewer.username',read_only=True)
    class Meta:
        model=ClaimAssessment
        fields=['id','status','method','rationale','confidence','reviewer','created_at']
        read_only_fields=['id','reviewer','created_at']
    def validate_confidence(self,value):
        if value is not None and (value<0 or value>1): raise serializers.ValidationError('Confidence must be between 0 and 1.')
        return value
    def validate(self,data):
        claim=self.context['claim']
        status_value=data.get('status')
        method=data.get('method')
        reviewer=self.context['request'].user
        if status_value==ClaimAssessment.Status.VERIFIED and method!=ClaimAssessment.Method.HUMAN:
            raise serializers.ValidationError({'method':'Only a human review can verify a claim.'})
        if status_value==ClaimAssessment.Status.VERIFIED and reviewer.pk==claim.created_by_id:
            raise serializers.ValidationError({'status':'The claim declarant cannot verify their own claim.'})
        if status_value==ClaimAssessment.Status.VERIFIED and not claim.evidence_links.exists():
            raise serializers.ValidationError({'status':'Attach evidence before verifying this claim.'})
        return data
    def create(self,validated_data):
        validated_data['claim']=self.context['claim']
        validated_data['reviewer']=self.context['request'].user
        return super().create(validated_data)
