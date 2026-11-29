from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework import serializers

from apps.datasets.models import Dataset, DatasetVersion
from apps.organizations.models import Organization
from apps.evidence.models import EvidenceItem
from .models import AccessGrant, GrantEvent, PolicyDecision

User = get_user_model()
BASE_ACTIONS = [
    "dataset.metadata.read", "dataset.metadata.update", "dataset.upload",
    "dataset.inspect", "claim.create", "evidence.create", "claim.review", "audit.read",
    "inspection.run", "finding.review", "passport.create", "passport.read",
]


class AccessGrantSerializer(serializers.ModelSerializer):
    organization_id = serializers.UUIDField(read_only=True)
    grantor = serializers.CharField(source="grantor.username", read_only=True)
    lifecycle_status = serializers.CharField(read_only=True)
    dataset = serializers.PrimaryKeyRelatedField(queryset=Dataset.objects.all())
    dataset_version = serializers.PrimaryKeyRelatedField(queryset=DatasetVersion.objects.all(), required=False, allow_null=True)
    subject_user = serializers.PrimaryKeyRelatedField(queryset=User.objects.all(), required=False, allow_null=True)
    subject_organization = serializers.PrimaryKeyRelatedField(queryset=Organization.objects.all(), required=False, allow_null=True)
    evidence_item = serializers.PrimaryKeyRelatedField(queryset=EvidenceItem.objects.all(), required=False, allow_null=True)

    class Meta:
        model = AccessGrant
        fields = [
            "id", "organization_id", "dataset", "dataset_version", "subject_user",
            "subject_organization", "action", "purpose", "basis", "evidence_item",
            "grantor", "starts_at", "expires_at", "created_at", "lifecycle_status",
        ]
        read_only_fields = ["id", "organization_id", "grantor", "created_at", "lifecycle_status"]

    def validate(self, data):
        org = self.context["organization"]
        dataset = data.get("dataset")
        version = data.get("dataset_version")
        user = data.get("subject_user")
        subject_org = data.get("subject_organization")
        if dataset.organization_id != org.pk:
            raise serializers.ValidationError({"dataset": "Dataset is not owned by this organisation."})
        if version and version.dataset_id != dataset.pk:
            raise serializers.ValidationError({"dataset_version": "Version must belong to the selected dataset."})
        if user and not user.is_active:
            raise serializers.ValidationError({"subject_user": "Inactive users cannot receive grants."})
        if bool(user) == bool(subject_org):
            raise serializers.ValidationError("Specify exactly one grantee: a user or organisation.")
        if subject_org and subject_org.pk == org.pk:
            raise serializers.ValidationError({"subject_organization": "Self-grants are not permitted."})
        evidence = data.get("evidence_item")
        if evidence and evidence.organization_id != org.pk:
            raise serializers.ValidationError({"evidence_item": "Evidence belongs to another organisation."})
        if evidence and evidence.dataset_id and evidence.dataset_id != dataset.pk:
            raise serializers.ValidationError({"evidence_item": "Evidence belongs to another dataset."})
        if evidence and evidence.dataset_version_id and evidence.dataset_version_id != (version.pk if version else None):
            raise serializers.ValidationError({"evidence_item": "Evidence version must match the grant version scope."})
        starts = data.get("starts_at") or timezone.now()
        if data.get("expires_at") and data["expires_at"] <= starts:
            raise serializers.ValidationError({"expires_at": "Expiry must be later than the start date."})
        return data

    def create(self, validated_data):
        validated_data["organization"] = self.context["organization"]
        validated_data["grantor"] = self.context["request"].user
        return super().create(validated_data)


class GrantEventSerializer(serializers.ModelSerializer):
    actor = serializers.CharField(source="actor.username", read_only=True)

    class Meta:
        model = GrantEvent
        fields = ["id", "event_type", "reason", "actor", "created_at"]
        read_only_fields = ["id", "actor", "created_at"]

    def validate(self, data):
        grant = self.context["grant"]
        event_type = data.get("event_type")
        actor = self.context["request"].user
        current = grant.lifecycle_status
        allowed = {
            "pending": {"approved", "rejected"},
            "active": {"revoked"},
            "scheduled": {"revoked"},
            "rejected": set(),
            "revoked": set(),
            "expired": set(),
        }
        if event_type not in allowed.get(current, set()):
            raise serializers.ValidationError({"event_type": "Invalid grant lifecycle transition."})
        if event_type in {"approved", "rejected"} and actor.pk == grant.grantor_id:
            raise serializers.ValidationError({"event_type": "Grantors cannot approve or reject their own grants."})
        if event_type == "approved" and not grant.evidence_item_id:
            raise serializers.ValidationError({"event_type": "A grant requires linked evidence before approval."})
        return data

    def create(self, validated_data):
        validated_data["grant"] = self.context["grant"]
        validated_data["actor"] = self.context["request"].user
        return super().create(validated_data)


class PolicyCheckSerializer(serializers.Serializer):
    action = serializers.ChoiceField(choices=[(value, value) for value in sorted(set(AccessGrant.Action.values) | set(BASE_ACTIONS))])
    purpose = serializers.ChoiceField(choices=AccessGrant.Purpose.choices)
    dataset_version = serializers.PrimaryKeyRelatedField(queryset=DatasetVersion.objects.all(), required=False, allow_null=True)

    def validate(self, data):
        version = data.get("dataset_version")
        if version and version.dataset_id != self.context["dataset"].pk:
            raise serializers.ValidationError({"dataset_version": "Version belongs to another dataset."})
        return data


class PolicySimulationSerializer(PolicyCheckSerializer):
    subject_user = serializers.PrimaryKeyRelatedField(queryset=User.objects.filter(is_active=True))


class PolicyDecisionSerializer(serializers.ModelSerializer):
    matched_grant_id = serializers.UUIDField(read_only=True)

    class Meta:
        model = PolicyDecision
        fields = [
            "id", "allowed", "reason_code", "explanation",
            "policy_version", "matched_grant_id", "created_at",
        ]
        read_only_fields = fields
