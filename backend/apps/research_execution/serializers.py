from rest_framework import serializers
from config.fields import BoundedJSONField
from apps.policy.models import AccessGrant

from .models import ExecutionEnvironment, ResearchExecution


class ExecutionQueueRequestSerializer(serializers.Serializer):
    purpose = serializers.ChoiceField(
        choices=AccessGrant.Purpose.choices,
        default="research_analysis",
    )


class ExecutionEnvironmentSerializer(serializers.ModelSerializer):
    dependencies = BoundedJSONField(
        max_bytes=32 * 1024,
        max_nodes=2048,
        max_depth=10,
        max_container_items=256,
        max_string_length=8192,
        required=False,
        default=dict,
        require_object=True,
    )
    hardware_profile = BoundedJSONField(
        max_bytes=8 * 1024,
        max_nodes=512,
        max_depth=8,
        max_container_items=30,
        max_string_length=1024,
        required=False,
        default=dict,
        require_object=True,
    )
    environment_variable_names = BoundedJSONField(
        max_bytes=8 * 1024,
        max_nodes=100,
        max_depth=2,
        max_container_items=50,
        max_string_length=128,
        required=False,
        default=list,
    )
    class Meta:
        model = ExecutionEnvironment
        fields = [
            "id", "name", "version", "description", "runtime", "runtime_version", "profile_sha256",
            "container_image", "container_image_digest",
            "source_repository_url", "source_revision",
            "dependency_lock_uri", "dependency_lock_sha256",
            "dependencies", "hardware_profile", "environment_variable_names",
            "created_by", "created_at",
        ]
        read_only_fields = ["id", "profile_sha256", "created_by", "created_at"]


class ResearchExecutionSerializer(serializers.ModelSerializer):
    snapshot_id = serializers.UUIDField()
    environment_id = serializers.UUIDField()
    parameters = BoundedJSONField(
        max_bytes=32 * 1024,
        max_nodes=2048,
        max_depth=10,
        max_container_items=256,
        max_string_length=8192,
        required=False,
        default=dict,
        require_object=True,
    )

    class Meta:
        model = ResearchExecution
        fields = [
            "id", "snapshot_id", "environment_id", "snapshot_sha256", "environment_sha256",
            "entrypoint", "parameters", "state", "output_manifest",
            "error_code", "executor_name", "executor_version",
            "requested_by", "created_at", "started_at", "finished_at",
        ]
        read_only_fields = [
            "id", "snapshot_sha256", "environment_sha256", "state", "output_manifest", "error_code",
            "executor_name", "executor_version", "requested_by",
            "created_at", "started_at", "finished_at",
        ]

    def create(self, validated_data):
        from apps.research_activity.models import ReproducibilitySnapshot
        project = self.context["project"]
        snapshot_id = validated_data.pop("snapshot_id")
        environment_id = validated_data.pop("environment_id")
        snapshot = ReproducibilitySnapshot.objects.filter(pk=snapshot_id, project=project).first()
        if snapshot is None:
            raise serializers.ValidationError({"snapshot_id": "Snapshot was not found in this project."})
        environment = ExecutionEnvironment.objects.filter(
            pk=environment_id, organization=project.organization,
        ).first()
        if environment is None:
            raise serializers.ValidationError({"environment_id": "Execution environment was not found in this organisation."})
        validated_data.pop("project", None)
        validated_data["project"] = project
        validated_data["snapshot"] = snapshot
        validated_data["environment"] = environment
        validated_data["snapshot_sha256"] = snapshot.manifest_sha256
        validated_data["requested_by"] = self.context["request"].user
        return ResearchExecution.objects.create(**validated_data)
