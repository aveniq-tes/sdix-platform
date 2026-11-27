from rest_framework import serializers
from .models import PolicyChangeSimulation
class PolicyChangeSimulationSerializer(serializers.ModelSerializer):
 dataset_id=serializers.UUIDField(read_only=True)
 requester=serializers.CharField(source="requested_by.username",read_only=True)
 subject_username=serializers.CharField(source="subject_user.username",read_only=True)
 target_grant_id=serializers.UUIDField(read_only=True)
 class Meta:
  model=PolicyChangeSimulation
  fields=["id","organization_id","dataset_id","dataset_version","requester","subject_user","subject_username","operation","target_grant_id","action","purpose","proposed_grant","snapshot","checksum_sha256","created_at"]
  read_only_fields=fields
