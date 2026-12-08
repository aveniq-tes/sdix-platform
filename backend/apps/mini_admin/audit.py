import ipaddress

from .models import MiniAdminAuditLog

# Only these metadata keys are persisted, and values are truncated. Tokens,
# authorization codes, cookies and raw OAuth responses must never be logged.
SAFE_METADATA_KEYS = {
    "action",
    "reason",
    "provider",
    "outcome",
    "email_domain",
    "previous_state",
    "new_state",
}


def _safe_metadata(data):
    safe = {}
    for key, value in (data or {}).items():
        if key not in SAFE_METADATA_KEYS:
            continue
        if isinstance(value, bool):
            safe[key] = value
        elif isinstance(value, (int, float)):
            safe[key] = value
        elif isinstance(value, str):
            safe[key] = value[:120]
    return safe


def _client_ip(request):
    if request is None:
        return None
    raw = (request.META.get("REMOTE_ADDR") or "").strip()
    if not raw:
        return None
    try:
        return str(ipaddress.ip_address(raw))
    except ValueError:
        return None


def record_mini_admin_event(
    *,
    event_type,
    actor=None,
    target=None,
    target_type="",
    request=None,
    metadata=None,
):
    """Persist an append-only mini admin audit event.

    The caller is responsible for passing only non-secret metadata. The helper
    filters metadata again so accidental extra fields are dropped.
    """

    target_id = ""
    if target is not None:
        target_id = str(getattr(target, "pk", target))[:64]

    user_agent = ""
    if request is not None:
        user_agent = (request.META.get("HTTP_USER_AGENT") or "")[:255]

    return MiniAdminAuditLog.objects.create(
        actor=actor if getattr(actor, "is_authenticated", False) else None,
        event_type=event_type[:64],
        target_type=(target_type or "")[:64],
        target_id=target_id,
        ip_address=_client_ip(request),
        user_agent=user_agent,
        metadata=_safe_metadata(metadata),
    )
