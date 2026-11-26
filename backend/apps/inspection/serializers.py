from rest_framework import serializers
from .models import Finding,FindingReview,InspectionRun

class InspectionRunSerializer(serializers.ModelSerializer):
    dataset_version_id=serializers.UUIDField(read_only=True)
    artifact_id=serializers.UUIDField(read_only=True)
    requested_by=serializers.CharField(source='requested_by.username',read_only=True)
    class Meta:
        model=InspectionRun
        fields=['id','dataset_version_id','artifact_id','state','inspector_name','inspector_version','config','summary','error_code','requested_by','created_at','started_at','finished_at']
        read_only_fields=fields

class FindingSerializer(serializers.ModelSerializer):
    run_id=serializers.UUIDField(read_only=True)
    class Meta:
        model=Finding
        fields=['id','run_id','code','category','severity','title','description','recommendation','locator','confidence','created_at']
        read_only_fields=fields

class FindingReviewSerializer(serializers.ModelSerializer):
    reviewer=serializers.CharField(source='reviewer.username',read_only=True)
    class Meta:
        model=FindingReview
        fields=['id','status','rationale','reviewer','created_at']
        read_only_fields=['id','reviewer','created_at']
    def create(self,validated_data):
        validated_data['finding']=self.context['finding']
        validated_data['reviewer']=self.context['request'].user
        return super().create(validated_data)
