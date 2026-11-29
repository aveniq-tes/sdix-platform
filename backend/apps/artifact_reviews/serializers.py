from rest_framework import serializers

from .models import ArtifactReview, ArtifactReviewEvent


class ArtifactReviewEventSerializer(serializers.ModelSerializer):
    actor_username = serializers.CharField(
        source="actor.username", read_only=True, default=None
    )

    class Meta:
        model = ArtifactReviewEvent
        fields = [
            "id", "event_type", "from_status", "to_status", "reason",
            "manifest_sha256", "metadata", "actor_username", "created_at",
        ]
        read_only_fields = fields


class ArtifactReviewListSerializer(serializers.ModelSerializer):
    created_by_username = serializers.CharField(
        source="created_by.username", read_only=True, default=None
    )
    gate_status = serializers.CharField(
        source="inspection_report.status", read_only=True, default="unknown"
    )
    event_count = serializers.IntegerField(source="events.count", read_only=True)

    class Meta:
        model = ArtifactReview
        fields = [
            "id", "status", "manifest_sha256", "gate_status", "event_count",
            "created_by_username", "created_at", "updated_at",
        ]
        read_only_fields = fields


class ArtifactReviewSerializer(serializers.ModelSerializer):
    created_by_username = serializers.CharField(
        source="created_by.username", read_only=True, default=None
    )
    events = ArtifactReviewEventSerializer(many=True, read_only=True)

    class Meta:
        model = ArtifactReview
        fields = [
            "id", "status", "manifest_sha256", "manifest_snapshot",
            "inspection_report", "created_by_username", "created_at",
            "updated_at", "events",
        ]
        read_only_fields = fields


class ArtifactReviewDecisionSerializer(serializers.Serializer):
    decision = serializers.ChoiceField(choices=["approve", "reject"])
    reason = serializers.CharField(max_length=4000, allow_blank=False, trim_whitespace=True)
    manifest_sha256 = serializers.RegexField(regex=r"^[0-9a-fA-F]{64}$")
