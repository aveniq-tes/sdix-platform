import re
from .models import AuditEvent

SAFE_METADATA_KEYS = {
    'version_number',
    'source_version_number',
    'output_version_number',
    'tag_count',
    'status',
    'member_role',
    'changed_fields',
    'reason',
    'worker_attempts',
    'delivery_attempts',
    'broker_attempts',
    'publication_count',
    'source',
    'outbox_event_id',
    'migration',
    'risk',
    'operation',
    'finding_count',
    'evidence_count',
    'records_removed',
    'output_version_id',
    'source_version_id',
    'execution_id',
    'rows_removed',
    'approval_id',
    'operator',
    'previous_broker_attempts',
    'previous_delivery_attempts',
    'previous_worker_attempts',
    'previous_last_error',
    'ticket',
    'service_identity',
}

def _safe_metadata(data):
    safe = {}
    for key, value in (data or {}).items():
        if key not in SAFE_METADATA_KEYS:
            continue
        if key == 'changed_fields' and isinstance(value, (list, tuple)):
            safe[key] = [str(item)[:64] for item in value[:20] if isinstance(item, str)]
        elif isinstance(value, (str, int, float, bool)) or value is None:
            if isinstance(value, str):
                max_length = 240 if key == 'previous_last_error' else 120
                safe[key] = value[:max_length]
            else:
                safe[key] = value
    return safe

def record_event(*, organization, actor, event_type, target_type, target_id, request=None, metadata=None):
    raw_id = request.headers.get('X-Request-ID', '') if request else ''
    correlation_id = re.sub(r'[^a-zA-Z0-9._:-]', '', raw_id)[:128]
    return AuditEvent.objects.create(
        organization=organization,
        actor=actor if getattr(actor, 'is_authenticated', False) else None,
        event_type=event_type,
        target_type=target_type,
        target_id=str(target_id)[:80],
        correlation_id=correlation_id,
        metadata=_safe_metadata(metadata),
    )
