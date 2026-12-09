from rest_framework import serializers
from config.fields import BoundedJSONField

from apps.policy.models import AccessGrant

from .models import (
    TransformationApproval,
    TransformationExecution,
    TransformationProposal,
    TransformationVerification,
)


class TransformationProposalCreateSerializer(serializers.Serializer):
    source_inspection = serializers.UUIDField()
    finding_ids = serializers.ListField(child=serializers.UUIDField(), allow_empty=False, max_length=20)
    evidence_ids = serializers.ListField(child=serializers.UUIDField(), allow_empty=False, max_length=20)
    operation = serializers.ChoiceField(choices=TransformationProposal.Operation.choices)
    parameters = BoundedJSONField(
        required=False,
        default=dict,
        max_bytes=4096,
        max_nodes=100,
        max_depth=4,
        max_container_items=30,
        max_string_length=1024,
        require_object=True,
    )
    purpose = serializers.ChoiceField(choices=AccessGrant.Purpose.choices)
    target_scope = BoundedJSONField(
        required=False,
        default=lambda: {"kind": "entire_dataset"},
        max_bytes=1024,
        max_nodes=20,
        max_depth=3,
        max_container_items=10,
        max_string_length=256,
        require_object=True,
    )

    def validate(self, attrs):
        if attrs["parameters"]:
            raise serializers.ValidationError({"parameters": "This operation accepts no parameters."})
        if attrs["target_scope"] != {"kind": "entire_dataset"}:
            raise serializers.ValidationError({"target_scope": "Only the entire dataset scope is supported."})
        if len(set(attrs["finding_ids"])) != len(attrs["finding_ids"]):
            raise serializers.ValidationError({"finding_ids": "Finding IDs must be unique."})
        if len(set(attrs.get("evidence_ids", []))) != len(attrs.get("evidence_ids", [])):
            raise serializers.ValidationError({"evidence_ids": "Evidence IDs must be unique."})
        return attrs


class TransformationProposalSerializer(serializers.ModelSerializer):
    finding_ids = serializers.SerializerMethodField()
    evidence_ids = serializers.SerializerMethodField()
    created_by_id = serializers.UUIDField(read_only=True)
    approval = serializers.SerializerMethodField()
    execution_id = serializers.SerializerMethodField()

    class Meta:
        model = TransformationProposal
        fields = [
            "id", "organization_id", "dataset_id", "source_version_id", "source_inspection_id",
            "source_artifact_id", "created_by_id", "finding_ids", "evidence_ids", "operation",
            "parameters", "target_scope", "purpose", "risk", "source_checksum_sha256",
            "operation_sha256", "preview_sha256", "preview", "impact", "status", "created_at",
            "approval", "execution_id",
        ]
        read_only_fields = fields

    def get_finding_ids(self, obj):
        return list(obj.findings.order_by("id").values_list("id", flat=True))

    def get_evidence_ids(self, obj):
        return list(obj.evidence.order_by("id").values_list("id", flat=True))

    def get_approval(self, obj):
        try:
            approval = obj.approval
        except TransformationApproval.DoesNotExist:
            return None
        return TransformationApprovalSerializer(approval).data

    def get_execution_id(self, obj):
        try:
            return obj.execution.pk
        except TransformationExecution.DoesNotExist:
            return None


class TransformationDecisionSerializer(serializers.Serializer):
    decision = serializers.ChoiceField(choices=TransformationApproval.Decision.choices)
    rationale = serializers.CharField(max_length=3000, trim_whitespace=True)

    def validate_rationale(self, value):
        if not value:
            raise serializers.ValidationError("A rationale is required.")
        return value


class TransformationExecutionSerializer(serializers.ModelSerializer):
    policy_decision_id = serializers.UUIDField(read_only=True)

    class Meta:
        model = TransformationExecution
        fields = [
            "id", "proposal_id", "requested_by_id", "policy_decision_id", "state", "attempt_count",
            "error_code", "output_version_id", "output_artifact_id", "started_at", "finished_at", "created_at",
        ]
        read_only_fields = fields


class TransformationVerificationSerializer(serializers.ModelSerializer):
    output_inspection_id = serializers.UUIDField(read_only=True)
    before_readiness_id = serializers.UUIDField(read_only=True)
    after_readiness_id = serializers.UUIDField(read_only=True)
    passport_id = serializers.UUIDField(read_only=True)

    class Meta:
        model = TransformationVerification
        fields = [
            "id", "execution_id", "state", "output_inspection_id", "before_readiness_id",
            "after_readiness_id", "passport_id", "comparison", "error_code", "started_at",
            "finished_at", "created_at",
        ]
        read_only_fields = fields


class TransformationApprovalSerializer(serializers.ModelSerializer):
    class Meta:
        model = TransformationApproval
        fields = ["id", "decision", "reviewer_id", "rationale", "created_at"]
        read_only_fields = fields


class TransformationOutboxRedriveSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=500, trim_whitespace=True)

    def validate_reason(self, value):
        if not value:
            raise serializers.ValidationError("A redrive reason is required.")
        return value
