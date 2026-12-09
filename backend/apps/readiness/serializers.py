from django.contrib.auth import get_user_model
from rest_framework import serializers
from config.fields import BoundedJSONField
from apps.policy.models import AccessGrant
from .models import ReadinessAssessment
User=get_user_model()
class ReadinessRequestSerializer(serializers.Serializer):
 purpose=serializers.ChoiceField(choices=AccessGrant.Purpose.choices)
 subject_user=serializers.PrimaryKeyRelatedField(queryset=User.objects.filter(is_active=True),required=False)
 declared_context=BoundedJSONField(required=False,default=dict,require_object=True,max_bytes=8*1024,max_nodes=64,max_depth=2,max_container_items=8,max_string_length=500)
 def validate_declared_context(self,value):
  if not isinstance(value,dict):raise serializers.ValidationError("Context must be a JSON object.")
  allowed={"description","geography","time_period","population","sampling_method","limitations","model_family","business_context"}
  unknown=set(value)-allowed
  if unknown:raise serializers.ValidationError({"unknown_keys":sorted(unknown)})
  for k,v in value.items():
   if not isinstance(v,str):raise serializers.ValidationError("Context values must be strings.")
   if len(v)>500:raise serializers.ValidationError(f"{k} is limited to 500 characters.")
  return value
class ReadinessAssessmentSerializer(serializers.ModelSerializer):
 dataset_id=serializers.UUIDField(source="dataset_version.dataset_id",read_only=True)
 version_number=serializers.IntegerField(source="dataset_version.version_number",read_only=True)
 requester=serializers.CharField(source="requested_by.username",read_only=True)
 subject_username=serializers.CharField(source="subject_user.username",read_only=True)
 class Meta:
  model=ReadinessAssessment
  fields=["id","dataset_id","dataset_version","version_number","requester","subject_user","subject_username","purpose","action","declared_context","outcome","profile_version","engine_version","snapshot","checksum_sha256","created_at"]
  read_only_fields=fields
