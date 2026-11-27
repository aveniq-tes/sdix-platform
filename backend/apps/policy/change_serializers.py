from django.utils import timezone
from rest_framework import serializers
from apps.datasets.models import Dataset,DatasetVersion
from apps.evidence.models import EvidenceItem
from .models import AccessGrant,PolicyChangeSimulation
class PolicyChangeRequestSerializer(serializers.Serializer):
 operation=serializers.ChoiceField(choices=PolicyChangeSimulation.Operation.choices)
 dataset=serializers.PrimaryKeyRelatedField(queryset=Dataset.objects.all())
 dataset_version=serializers.PrimaryKeyRelatedField(queryset=DatasetVersion.objects.all(),required=False,allow_null=True)
 target_grant=serializers.PrimaryKeyRelatedField(queryset=AccessGrant.objects.all(),required=False)
 subject_user=serializers.PrimaryKeyRelatedField(queryset=__import__("django.contrib.auth",fromlist=["get_user_model"]).get_user_model().objects.filter(is_active=True),required=False)
 action=serializers.ChoiceField(choices=AccessGrant.Action.choices,required=False)
 purpose=serializers.ChoiceField(choices=AccessGrant.Purpose.choices,required=False)
 evidence_item=serializers.PrimaryKeyRelatedField(queryset=EvidenceItem.objects.all(),required=False)
 starts_at=serializers.DateTimeField(required=False)
 expires_at=serializers.DateTimeField(required=False,allow_null=True)
 def validate(self,data):
  org=self.context["organization"];op=data["operation"];dataset=data["dataset"];version=data.get("dataset_version")
  if dataset.organization_id!=org.pk:raise serializers.ValidationError({"dataset":"Dataset must belong to this organisation."})
  if version and version.dataset_id!=dataset.pk:raise serializers.ValidationError({"dataset_version":"Version must belong to selected dataset."})
  if op==PolicyChangeSimulation.Operation.REVOKE:
   grant=data.get("target_grant")
   if not grant:raise serializers.ValidationError({"target_grant":"Required for revoke simulation."})
   if grant.organization_id!=org.pk or grant.dataset_id!=dataset.pk:raise serializers.ValidationError({"target_grant":"Grant is outside selected tenant or dataset."})
   if grant.lifecycle_status not in {"active","scheduled"}:raise serializers.ValidationError({"target_grant":"Only active or scheduled grants can be simulated for revocation."})
   if version and grant.dataset_version_id and grant.dataset_version_id!=version.pk:raise serializers.ValidationError({"dataset_version":"Version conflicts with grant scope."})
   if data.get("action") and data["action"]!=grant.action:raise serializers.ValidationError({"action":"Action must match target grant."})
   if data.get("purpose") and data["purpose"]!=grant.purpose:raise serializers.ValidationError({"purpose":"Purpose must match target grant."})
   if grant.subject_user_id:
    if data.get("subject_user") and data["subject_user"].pk!=grant.subject_user_id:raise serializers.ValidationError({"subject_user":"Subject differs from target grant."})
    data["subject_user"]=grant.subject_user
   elif grant.subject_organization_id:
    if data.get("subject_user") and not grant.subject_organization.memberships.filter(user=data["subject_user"],is_active=True).exists():raise serializers.ValidationError({"subject_user":"Subject must be an active member of grantee organisation."})
   data["action"]=grant.action;data["purpose"]=grant.purpose
  else:
   if not data.get("subject_user"):raise serializers.ValidationError({"subject_user":"Required for proposed grant."})
   if not data.get("action") or not data.get("purpose"):raise serializers.ValidationError("Action and purpose are required for a proposed grant.")
   evidence=data.get("evidence_item")
   if not evidence:raise serializers.ValidationError({"evidence_item":"Proposed grants must include evidence reference."})
   if evidence.organization_id!=org.pk:raise serializers.ValidationError({"evidence_item":"Evidence must belong to this organisation."})
   if evidence.dataset_id and evidence.dataset_id!=dataset.pk:raise serializers.ValidationError({"evidence_item":"Evidence belongs to another dataset."})
   if evidence.dataset_version_id and version and evidence.dataset_version_id!=version.pk:raise serializers.ValidationError({"evidence_item":"Evidence version conflicts with selected version."})
  starts=data.get("starts_at") or timezone.now();expiry=data.get("expires_at")
  if expiry and expiry<=starts:raise serializers.ValidationError({"expires_at":"Expiry must be later than start."})
  data["starts_at"]=starts
  return data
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
