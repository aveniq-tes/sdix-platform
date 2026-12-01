from rest_framework import serializers

from .models import ProjectDataset, ResearchProject


class ResearchProjectSerializer(serializers.ModelSerializer):
    organization_id = serializers.UUIDField(read_only=True)
    created_by = serializers.CharField(source="created_by.username", read_only=True)
    dataset_count = serializers.SerializerMethodField()

    class Meta:
        model = ResearchProject
        fields = [
            "id",
            "organization_id",
            "title",
            "abstract",
            "research_question",
            "objectives",
            "status",
            "created_by",
            "created_at",
            "updated_at",
            "dataset_count",
        ]
        read_only_fields = [
            "id",
            "organization_id",
            "created_by",
            "created_at",
            "updated_at",
            "dataset_count",
        ]
        extra_kwargs = {
            "abstract": {"max_length": 10000},
            "research_question": {"max_length": 5000},
        }

    def get_dataset_count(self, obj):
        annotated_count = getattr(obj, "dataset_count", None)
        if annotated_count is not None:
            return annotated_count
        return obj.dataset_links.count()

    def validate_objectives(self, value):
        if not isinstance(value, list):
            raise serializers.ValidationError("Objectives must be a list.")
        if len(value) > 30 or any(
            not isinstance(item, str) or len(item) > 500 for item in value
        ):
            raise serializers.ValidationError(
                "Provide at most 30 text objectives, each no longer than 500 characters."
            )
        return value


class ProjectDatasetSerializer(serializers.ModelSerializer):
    dataset_version_id = serializers.UUIDField(write_only=True)
    dataset_version = serializers.SerializerMethodField()
    dataset_id = serializers.UUIDField(
        source="dataset_version.dataset_id",
        read_only=True,
    )
    dataset_name = serializers.CharField(
        source="dataset_version.dataset.name",
        read_only=True,
    )
    version_number = serializers.IntegerField(
        source="dataset_version.version_number",
        read_only=True,
    )
    added_by = serializers.CharField(source="added_by.username", read_only=True)

    class Meta:
        model = ProjectDataset
        fields = [
            "id",
            "dataset_id",
            "dataset_name",
            "dataset_version_id",
            "version_number",
            "purpose",
            "added_by",
            "created_at",
            "dataset_version",
        ]
        read_only_fields = [
            "id",
            "dataset_id",
            "dataset_name",
            "version_number",
            "added_by",
            "created_at",
            "dataset_version",
        ]

    def get_dataset_version(self, obj):
        return {
            "id": str(obj.dataset_version_id),
            "version_number": obj.dataset_version.version_number,
            "label": obj.dataset_version.label,
            "checksum_sha256": obj.dataset_version.checksum_sha256,
        }
