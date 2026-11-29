from rest_framework import serializers
from .models import ArtifactReview, ArtifactReviewEvent

class ArtifactReviewEventSerializer(serializers.ModelSerializer):
    actor_id = serializers.UUIDField(source="actor_id", read_only=True)
    class Meta:
        model = ArtifactReviewEvent
        fields = ["id", "event_type", "from_status", "to_status", "reason", "manifest_sha256", "metadata", "actor_id", "created_at"]
        read_only_fields = fields

class ArtifactReviewSerializer(serializers.ModelSerializer):
    created_by_id = serializers.UUIDField(read_only=True)
    gate_status = serializers.SerializerMethodField()
    approval_allowed = serializers.SerializerMethodField()
    events = ArtifactReviewEventSerializer(many=True, read_only=True)
    class Meta:
        model = ArtifactReview
        fields = ["id", "organization_id", "created_by_id", "manifest_sha256", "manifest_snapshot", "status", "gate_status", "approval_allowed", "created_at", "updated_at", "events"]
        read_only_fields = fields
    def get_gate_status(self, obj):
        return obj.inspection_report.get("status", "unknown")
    def get_approval_allowed(self, obj):
        return obj.inspection_report.get("approval_allowed") is True
