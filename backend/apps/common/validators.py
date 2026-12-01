"""Reusable validators for client-supplied data."""

import json

from rest_framework.exceptions import ValidationError


def validate_json_bounds(value, *, max_bytes, max_depth, label='Value'):
    """Reject JSON documents that are too large or too deeply nested.

    Many JSON columns are later copied into snapshots, passports and exports,
    so an unbounded value is amplified every time it is reused. Depth is
    checked first, iteratively, so that hostile nesting cannot exhaust the
    interpreter stack while the size is being measured.
    """
    pending = [(value, 1)]
    while pending:
        node, depth = pending.pop()
        if depth > max_depth:
            raise ValidationError(f'{label} is nested more than {max_depth} levels deep.')
        if isinstance(node, dict):
            pending.extend((child, depth + 1) for child in node.values())
        elif isinstance(node, list):
            pending.extend((child, depth + 1) for child in node)

    encoded = json.dumps(value, separators=(',', ':'), ensure_ascii=False)
    if len(encoded.encode('utf-8')) > max_bytes:
        raise ValidationError(f'{label} exceeds the {max_bytes}-byte limit.')
    return value
