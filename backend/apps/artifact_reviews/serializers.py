from rest_framework import serializers

from .models import ArtifactReview, ArtifactReviewEvent, ArtifactReviewFile


class ArtifactReviewFileSerializer(serializers.ModelSerializer):
    class Meta:
        model = ArtifactReviewFile
        fields = ["id", "relative_path", "extension", "size_bytes", "sha256", "created_at"]
        read_only_fields = fields


class ArtifactReviewEventSerializer(serializers.ModelSerializer):
    actor_username = serializers.CharField(source="actor.username", read_only=True, default=None)

    class Meta:
        model = ArtifactReviewEvent
        fields = ["id", "event_type", "from_status", "to_status", "reason", "manifest_sha256", "metadata", "actor_username", "created_at"]
        read_only_fields = fields


class ArtifactReviewListSerializer(serializers.ModelSerializer):
    created_by_username = serializers.CharField(source="created_by.username", read_only=True, default=None)
    gate_status = serializers.CharField(source="inspection_report.status", read_only=True, default="unknown")
    event_count = serializers.SerializerMethodField()
    file_count = serializers.SerializerMethodField()

    def get_event_count(self, obj):
        return obj.events.count()

    def get_file_count(self, obj):
        return obj.files.count()

    class Meta:
        model = ArtifactReview
        fields = ["id", "status", "manifest_sha256", "gate_status", "event_count", "file_count", "created_by_username", "created_at", "updated_at"]
        read_only_fields = fields


class ArtifactReviewSerializer(serializers.ModelSerializer):
    created_by_username = serializers.CharField(source="created_by.username", read_only=True, default=None)
    gate_status = serializers.CharField(source="inspection_report.status", read_only=True, default="unknown")
    approval_allowed = serializers.SerializerMethodField()
    file_count = serializers.SerializerMethodField()
    files = ArtifactReviewFileSerializer(many=True, read_only=True)
    events = ArtifactReviewEventSerializer(many=True, read_only=True)

    class Meta:
        model = ArtifactReview
        fields = ["id", "status", "manifest_sha256", "gate_status", "approval_allowed", "file_count", "files", "created_by_username", "created_at", "updated_at", "events"]
        read_only_fields = fields

    def get_file_count(self, obj):
        return obj.files.count()

    def get_approval_allowed(self, obj):
        if (obj.status != ArtifactReview.Status.REVIEW_PENDING
                or obj.inspection_report.get("approval_allowed") is not True):
            return False
        files = obj.files.all()
        if not files.exists() or files.filter(artifact__isnull=True).exists():
            return False
        if files.exclude(artifact__state="clean").exists():
            return False
        if files.filter(artifact__scanner_name="").exists():
            return False
        if files.filter(artifact__scanner_version="").exists():
            return False
        return True


class ArtifactReviewDecisionSerializer(serializers.Serializer):
    decision = serializers.ChoiceField(choices=["approve", "reject"])
    reason = serializers.CharField(max_length=4000, allow_blank=False, trim_whitespace=True)
    manifest_sha256 = serializers.RegexField(regex=r"^[0-9a-fA-F]{64}$")


class ArtifactPromotionRequestSerializer(serializers.Serializer):
    destination_type = serializers.ChoiceField(choices=["project", "dataset"])
    destination_id = serializers.UUIDField()
    idempotency_key = serializers.CharField(max_length=128, trim_whitespace=True)
    manifest_sha256 = serializers.RegexField(regex=r"^[0-9a-fA-F]{64}$")
    rationale = serializers.CharField(max_length=1000, required=False, allow_blank=True, trim_whitespace=True)


class ArtifactPromotionSerializer(serializers.ModelSerializer):
    review_id = serializers.UUIDField(source="review_id", read_only=True)
    requested_by_username = serializers.CharField(source="requester.username", read_only=True)
    class Meta:
        from .models import ArtifactPromotion
        model = ArtifactPromotion
        fields = [
            "id", "review_id", "destination_type", "destination_id",
            "manifest_sha256", "status", "attempts", "requested_by_username",
            "created_at", "updated_at", "completed_at",
        ]
        read_only_fields = fields
