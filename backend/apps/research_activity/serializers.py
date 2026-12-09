from rest_framework import serializers
from config.fields import BoundedJSONField

from .models import ResearchActivity


DETAIL_REQUIREMENTS = {
    ResearchActivity.ActivityType.PROTOCOL: {
        "method": "Describe the research method.",
        "procedure": "Describe the procedure.",
    },
    ResearchActivity.ActivityType.OBSERVATION: {
        "observation": "Describe what was observed.",
        "conditions": "Record the relevant observation conditions.",
    },
    ResearchActivity.ActivityType.EXPERIMENT: {
        "procedure": "Describe the experimental procedure.",
        "result": "Record the experimental result or its current status.",
    },
    ResearchActivity.ActivityType.DECISION: {
        "rationale": "Explain why this decision was made.",
    },
    ResearchActivity.ActivityType.NOTE: {},
}


class ResearchActivitySerializer(serializers.ModelSerializer):
    recorded_by = serializers.CharField(source="recorded_by.username", read_only=True)
    dataset_version_id = serializers.UUIDField(required=False, allow_null=True)
    inspection_run_id = serializers.UUIDField(required=False, allow_null=True)
    supersedes_id = serializers.UUIDField(required=False, allow_null=True)
    details = BoundedJSONField(
        max_bytes=16 * 1024,
        max_nodes=512,
        max_depth=8,
        max_container_items=100,
        max_string_length=4096,
        required=False,
        default=dict,
        require_object=True,
    )

    class Meta:
        model = ResearchActivity
        fields = [
            "id",
            "project",
            "activity_type",
            "title",
            "content",
            "details",
            "occurred_at",
            "recorded_by",
            "dataset_version_id",
            "inspection_run_id",
            "supersedes_id",
            "recorded_at",
        ]
        read_only_fields = ["id", "project", "recorded_by", "recorded_at"]

    def validate_details(self, value):
        if not isinstance(value, dict):
            raise serializers.ValidationError("Details must be a JSON object.")
        if len(value) > 30:
            raise serializers.ValidationError("Use no more than 30 structured detail fields.")
        for key, item in value.items():
            if not isinstance(key, str) or len(key) > 64:
                raise serializers.ValidationError("Detail field names must be 64 characters or fewer.")
            if not isinstance(item, (str, int, float, bool, list, dict)) and item is not None:
                raise serializers.ValidationError("Details must contain JSON-compatible values.")
        return value

    def validate(self, attrs):
        activity_type = attrs.get(
            "activity_type",
            getattr(self.instance, "activity_type", None),
        )
        details = attrs.get("details", {})
        requirements = DETAIL_REQUIREMENTS.get(activity_type, {})
        missing = [
            key for key in requirements
            if key not in details or details[key] in ("", None, [], {})
        ]
        if missing:
            raise serializers.ValidationError({
                "details": {
                    key: requirements[key] for key in missing
                }
            })
        return attrs

    def create(self, validated_data):
        validated_data["project"] = self.context["project"]
        validated_data["recorded_by"] = self.context["request"].user
        return super().create(validated_data)
