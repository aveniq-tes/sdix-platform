from rest_framework import serializers
from .models import PassportSnapshot

class PassportSnapshotSerializer(serializers.ModelSerializer):
    dataset_version_id=serializers.UUIDField(read_only=True)
    created_by=serializers.CharField(source='created_by.username',read_only=True)
    class Meta:
        model=PassportSnapshot
        fields=['id','dataset_version_id','revision','schema_version','visibility','content','checksum_sha256','created_by','created_at']
        read_only_fields=fields
