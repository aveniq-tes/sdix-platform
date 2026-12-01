from datetime import datetime

from django.core.cache import cache
from django.db.models import Min
from django.utils import timezone
from rest_framework.permissions import IsAdminUser
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.authn.permissions import APIKeyScopePermission

from .models import InspectionOutboxEvent, InspectionRun
from .tasks import WORKER_HEARTBEAT_CACHE_KEY

WORKER_HEARTBEAT_MAX_AGE_SECONDS = 150
QUEUE_WARNING_AGE_SECONDS = 300
OUTBOX_WARNING_AGE_SECONDS = 120


def _age_seconds(value, now):
    if value is None:
        return None
    return max(0, int((now - value).total_seconds()))


class InspectionOperationsView(APIView):
    """Admin-only operational snapshot; never returns dataset or event payloads.

    The data is global (cross-tenant), so it is reachable only with a staff
    session. API keys are organisation-scoped and are refused outright.
    """

    permission_classes = [IsAdminUser, APIKeyScopePermission]
    allow_api_keys = False

    def get(self, request):
        now = timezone.now()

        queued = InspectionRun.objects.filter(state=InspectionRun.State.QUEUED)
        running = InspectionRun.objects.filter(state=InspectionRun.State.RUNNING)
        pending = InspectionOutboxEvent.objects.filter(
            status=InspectionOutboxEvent.Status.PENDING
        )
        dead = InspectionOutboxEvent.objects.filter(
            status=InspectionOutboxEvent.Status.DEAD
        )

        oldest_queued = queued.aggregate(value=Min("created_at"))["value"]
        oldest_pending = pending.aggregate(value=Min("created_at"))["value"]

        heartbeat_raw = cache.get(WORKER_HEARTBEAT_CACHE_KEY)
        heartbeat_at = None
        if heartbeat_raw:
            try:
                heartbeat_at = datetime.fromisoformat(heartbeat_raw)
                if timezone.is_naive(heartbeat_at):
                    heartbeat_at = timezone.make_aware(heartbeat_at)
            except (TypeError, ValueError):
                heartbeat_at = None

        heartbeat_age = _age_seconds(heartbeat_at, now)
        worker_healthy = (
            heartbeat_age is not None
            and heartbeat_age <= WORKER_HEARTBEAT_MAX_AGE_SECONDS
        )

        queued_age = _age_seconds(oldest_queued, now)
        pending_age = _age_seconds(oldest_pending, now)
        dead_count = dead.count()

        alerts = []
        if not worker_healthy:
            alerts.append("inspection_worker_heartbeat_missing_or_stale")
        if queued_age is not None and queued_age > QUEUE_WARNING_AGE_SECONDS:
            alerts.append("inspection_queue_wait_exceeds_5_minutes")
        if pending_age is not None and pending_age > OUTBOX_WARNING_AGE_SECONDS:
            alerts.append("outbox_pending_age_exceeds_2_minutes")
        if dead_count:
            alerts.append("outbox_dead_letter_events_present")

        return Response({
            "status": "healthy" if not alerts else "degraded",
            "generated_at": now.isoformat(),
            "worker": {
                "queue": "inspections",
                "status": "healthy" if worker_healthy else "stale_or_unknown",
                "last_heartbeat_at": heartbeat_at.isoformat() if heartbeat_at else None,
                "heartbeat_age_seconds": heartbeat_age,
                "heartbeat_max_age_seconds": WORKER_HEARTBEAT_MAX_AGE_SECONDS,
            },
            "inspections": {
                "queued": queued.count(),
                "running": running.count(),
                "oldest_queued_age_seconds": queued_age,
            },
            "outbox": {
                "pending": pending.count(),
                "oldest_pending_age_seconds": pending_age,
                "dead_letter": dead_count,
            },
            "alerts": alerts,
        })
