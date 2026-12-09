from rest_framework import serializers
from config.fields import BoundedJSONField
from .models import Dataset, DatasetVersion

class DatasetSerializer(serializers.ModelSerializer):
    organization_id = serializers.UUIDField(read_only=True)
    created_by = serializers.CharField(source='created_by.username', read_only=True)
    versions_count = serializers.SerializerMethodField()
    class Meta:
        model = Dataset
        fields = ['id','organization_id','name','description','status','tags','created_by','created_at','updated_at','versions_count']
        read_only_fields = ['id','organization_id','created_by','created_at','updated_at','versions_count']
    def get_versions_count(self, obj): return obj.versions.count()
    def validate_tags(self, value):
        if not isinstance(value,list) or any(not isinstance(tag,str) for tag in value):
            raise serializers.ValidationError('Tags must be a list of strings.')
        if len(value)>50 or any(len(tag)>64 for tag in value):
            raise serializers.ValidationError('Tags are limited to 50 entries of 64 characters.')
        return value

class DatasetVersionSerializer(serializers.ModelSerializer):
    created_by = serializers.CharField(source='created_by.username', read_only=True)
    schema_snapshot = BoundedJSONField(
        max_bytes=32 * 1024,
        max_nodes=2048,
        max_depth=10,
        max_container_items=256,
        max_string_length=8192,
        required=False,
        require_object=True,
    )
    provenance_declaration = BoundedJSONField(
        max_bytes=32 * 1024,
        max_nodes=2048,
        max_depth=10,
        max_container_items=256,
        max_string_length=8192,
        required=False,
        require_object=True,
    )
    class Meta:
        model = DatasetVersion
        fields = ['id','version_number','label','description','checksum_sha256','byte_size','record_count','schema_snapshot','provenance_declaration','created_by','created_at']
        read_only_fields = ['id','version_number','created_by','created_at']
    def validate_checksum_sha256(self, value):
        if value and (len(value)!=64 or any(ch not in '0123456789abcdefABCDEF' for ch in value)):
            raise serializers.ValidationError('Expected a 64-character SHA-256 hexadecimal digest.')
        return value.lower()
    def validate_schema_snapshot(self, value):
        if not isinstance(value,dict): raise serializers.ValidationError('Must be a JSON object.')
        return value
    def validate_provenance_declaration(self, value):
        if not isinstance(value,dict): raise serializers.ValidationError('Must be a JSON object.')
        return value
