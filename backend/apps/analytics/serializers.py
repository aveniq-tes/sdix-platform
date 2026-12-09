from rest_framework import serializers

from .definitions import (
    ANALYTICS_PURPOSES,
    DEFAULT_GRANULARITY,
    DEFAULT_PURPOSE,
    GRANULARITIES,
)
from .filters import AnalyticsFilterError, resolve_date_range


class AnalyticsQuerySerializer(serializers.Serializer):
    start = serializers.DateField(required=False)
    end = serializers.DateField(required=False)
    granularity = serializers.ChoiceField(
        choices=GRANULARITIES,
        default=DEFAULT_GRANULARITY,
    )
    purpose = serializers.ChoiceField(
        choices=tuple(ANALYTICS_PURPOSES),
        default=DEFAULT_PURPOSE,
    )

    allowed_filters = {"start", "end", "granularity", "purpose"}

    def to_internal_value(self, data):
        unknown = set(data.keys()) - self.allowed_filters
        if unknown:
            raise serializers.ValidationError(
                {key: "Unknown analytics filter." for key in sorted(unknown)}
            )
        return super().to_internal_value(data)

    def validate(self, attrs):
        try:
            start_date, end_date = resolve_date_range(
                attrs.get("start"),
                attrs.get("end"),
                granularity=attrs["granularity"],
            )
        except AnalyticsFilterError as exception:
            raise serializers.ValidationError({"date_range": str(exception)})
        return {
            "start_date": start_date,
            "end_date": end_date,
            "granularity": attrs["granularity"],
            "purpose": attrs["purpose"],
        }


# Backwards-compatible name used by the Phase 2 intake endpoint and tests.
IntakeAnalyticsQuerySerializer = AnalyticsQuerySerializer
