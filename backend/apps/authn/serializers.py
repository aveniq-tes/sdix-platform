from rest_framework import serializers

from .models import APIKey

VALID_SCOPES = {
    "organizations.read", "projects.read", "projects.write",
    "datasets.read", "datasets.write", "uploads.create",
    "claims.read", "claims.write", "evidence.write", "reviews.write", "audit.read",
    "grants.read", "grants.manage", "policy.check", "policy.simulate",
    "policy.change.read", "policy.change.simulate",
    "inspection.read", "inspection.run", "findings.read", "findings.review",
    "passports.read", "passports.create",
    "lineage.read", "lineage.write", "lineage.map",
    "readiness.read", "readiness.create",
    "analytics.read",
    "transformations.read", "transformations.write", "transformations.approve", "transformations.execute",
    "transformations.verify", "transformations.redrive",
}


class APIKeyMetadataSerializer(serializers.ModelSerializer):
    class Meta:
        model = APIKey
        fields = ["id", "name", "prefix", "scopes", "created_at", "expires_at", "revoked_at", "last_used_at"]
        read_only_fields = fields


class APIKeyCreateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=120)
    scopes = serializers.ListField(
        child=serializers.ChoiceField(choices=sorted(VALID_SCOPES)),
        min_length=1,
        max_length=12,
    )
    expires_at = serializers.DateTimeField(required=False, allow_null=True)

    def validate_scopes(self, value):
        if len(value) != len(set(value)):
            raise serializers.ValidationError("Duplicate scopes are not allowed.")
        return value

    def validate_expires_at(self, value):
        from django.utils import timezone
        if value and value <= timezone.now():
            raise serializers.ValidationError("Expiry must be in the future.")
        return value
