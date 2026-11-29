import logging
from datetime import timedelta

from celery import shared_task
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from .models import InspectionOutboxEvent, InspectionRun
from .services import execute_inspection, find_stale_inspection_ids

logger = logging.getLogger(__name__)

OUTBOX_MAX_ATTEMPTS = 12
OUTBOX_BASE_DELAY_SECONDS = 15
OUTBOX_MAX_DELAY_SECONDS = 15 * 60
WORKER_HEARTBEAT_CACHE_KEY = "sdix:worker:heartbeat:inspections"


@shared_task(name="sdix.worker.healthcheck")
def worker_healthcheck():
    """Small operational task used to verify queue and worker connectivity."""
    return "ok"


@shared_task(name="sdix.inspection.dispatch_outbox")
def dispatch_inspection_outbox_task(batch_size=100):
    """Deliver durable inspection commands to Celery with bounded retry."""
    now = timezone.now()
    event_ids = list(
        InspectionOutboxEvent.objects.filter(
            status=InspectionOutboxEvent.Status.PENDING,
            next_attempt_at__lte=now,
        ).order_by("created_at").values_list("id", flat=True)[:batch_size]
    )
    published = 0
    retried = 0
    dead = 0

    for event_id in event_ids:
        # Lock and re-check each event so multiple dispatcher processes do not
        # independently advance its retry state.
        with transaction.atomic():
            event = (
                InspectionOutboxEvent.objects.select_for_update()
                .filter(
                    pk=event_id,
                    status=InspectionOutboxEvent.Status.PENDING,
                    next_attempt_at__lte=timezone.now(),
                )
                .first()
            )
            if event is None:
                continue
            try:
                if event.event_type != "inspection.execute":
                    raise ValueError("unsupported_outbox_event")
                run_id = event.payload["run_id"]
                if str(run_id) != str(event.aggregate_id):
                    raise ValueError("outbox_aggregate_mismatch")
                execute_inspection_task.apply_async(
                    args=[str(run_id)],
                    queue="inspections",
                    task_id=f"inspection-outbox-{event.pk}",
                )
            except Exception as exc:
                event.attempts += 1
                event.last_error = (
                    str(exc)[:240] if isinstance(exc, (ValueError, KeyError))
                    else "broker_dispatch_failed"
                )
                if event.attempts >= OUTBOX_MAX_ATTEMPTS:
                    event.status = InspectionOutboxEvent.Status.DEAD
                    dead += 1
                else:
                    delay = min(
                        OUTBOX_BASE_DELAY_SECONDS * (2 ** (event.attempts - 1)),
                        OUTBOX_MAX_DELAY_SECONDS,
                    )
                    event.next_attempt_at = timezone.now() + timedelta(seconds=delay)
                    retried += 1
                event.save(update_fields=[
                    "attempts", "last_error", "status", "next_attempt_at"
                ])
            else:
                event.status = InspectionOutboxEvent.Status.PUBLISHED
                event.published_at = timezone.now()
                event.last_error = ""
                event.save(update_fields=["status", "published_at", "last_error"])
                published += 1

    return {"published": published, "retried": retried, "dead": dead}


@shared_task(name="sdix.inspection.recover_stale")
def recover_stale_inspections_task():
    """Record worker activity and re-dispatch inspections with expired leases."""
    # Monitoring must never prevent the recovery task from doing its main job.
    try:
        cache.set(
            WORKER_HEARTBEAT_CACHE_KEY,
            timezone.now().isoformat(),
            timeout=180,
        )
    except Exception:
        logger.exception("Could not update inspection worker heartbeat")

    stale_ids = find_stale_inspection_ids()
    dispatched = 0
    for run_id in stale_ids:
        execute_inspection_task.apply_async(args=[str(run_id)], queue="inspections")
        dispatched += 1
    return {"dispatched": dispatched}


@shared_task(
    bind=True,
    name="sdix.inspection.execute",
    acks_late=True,
)
def execute_inspection_task(self, run_id):
    """Execute or safely reclaim a persisted inspection run."""
    run = InspectionRun.objects.filter(pk=run_id).first()
    if run is None:
        return "missing"
    run = execute_inspection(run)
    return run.state
