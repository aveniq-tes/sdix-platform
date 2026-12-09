import json
import math

from rest_framework import serializers


class BoundedJSONField(serializers.JSONField):
    """A JSON field with explicit byte, nesting, container and value limits."""

    def __init__(
        self,
        *,
        max_bytes=16 * 1024,
        max_nodes=1000,
        max_depth=8,
        max_container_items=100,
        max_string_length=4096,
        require_object=False,
        **kwargs,
    ):
        self.max_bytes = max_bytes
        self.max_nodes = max_nodes
        self.max_depth = max_depth
        self.max_container_items = max_container_items
        self.max_string_length = max_string_length
        self.require_object = require_object
        super().__init__(**kwargs)

    def to_internal_value(self, data):
        try:
            value = super().to_internal_value(data)
        except serializers.ValidationError:
            raise
        except (RecursionError, TypeError, ValueError):
            raise serializers.ValidationError("Value must contain valid JSON data.") from None
        if self.require_object and not isinstance(value, dict):
            raise serializers.ValidationError("Must be a JSON object.")

        stack = [(value, 0)]
        node_count = 0
        try:
            while stack:
                item, depth = stack.pop()
                node_count += 1
                if node_count > self.max_nodes or depth > self.max_depth:
                    raise serializers.ValidationError(
                        "JSON structure exceeds the configured complexity limit."
                    )
                if isinstance(item, dict):
                    if len(item) > self.max_container_items:
                        raise serializers.ValidationError(
                            "JSON object contains too many entries."
                        )
                    for key, child in item.items():
                        if not isinstance(key, str) or len(key) > self.max_string_length:
                            raise serializers.ValidationError(
                                "JSON object keys exceed the configured length limit."
                            )
                        stack.append((child, depth + 1))
                elif isinstance(item, list):
                    if len(item) > self.max_container_items:
                        raise serializers.ValidationError(
                            "JSON array contains too many entries."
                        )
                    stack.extend((child, depth + 1) for child in item)
                elif isinstance(item, str):
                    if len(item) > self.max_string_length:
                        raise serializers.ValidationError(
                            "JSON string exceeds the configured length limit."
                        )
                elif isinstance(item, float) and not math.isfinite(item):
                    raise serializers.ValidationError("JSON numbers must be finite.")
                elif item is not None and not isinstance(item, (bool, int, float)):
                    raise serializers.ValidationError("Value must contain JSON data only.")

            encoded = json.dumps(
                value,
                separators=(",", ":"),
                ensure_ascii=False,
                allow_nan=False,
            ).encode("utf-8")
        except serializers.ValidationError:
            raise
        except (RecursionError, TypeError, ValueError, UnicodeEncodeError):
            raise serializers.ValidationError("Value must contain valid JSON data.") from None

        if len(encoded) > self.max_bytes:
            raise serializers.ValidationError(
                f"JSON value must be no larger than {self.max_bytes} bytes."
            )
        return value