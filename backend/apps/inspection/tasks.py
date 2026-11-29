from celery import shared_task

from .models import InspectionRun
from .services import execute_inspection


@shared_task(name="sdix.worker.healthcheck")
def worker_healthcheck():
    """Small operational task used to verify queue and worker connectivity."""
    return "ok"


@shared_task(
    bind=True,
    name="sdix.inspection.execute",
    acks_late=True,
)
def execute_inspection_task(self, run_id):
    """Execute a persisted inspection run from the dedicated worker queue."""
    run = InspectionRun.objects.filter(pk=run_id).first()
    if run is None:
        return "missing"

    # Avoid executing completed/failed/cancelled jobs again. The service uses
    # row locking to protect the queued -> running claim against concurrency.
    if run.state != InspectionRun.State.QUEUED:
        return run.state

    run = execute_inspection(run)
    return run.state
