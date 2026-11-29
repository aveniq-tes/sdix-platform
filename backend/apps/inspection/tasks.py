from celery import shared_task

from .models import InspectionRun
from .services import execute_inspection, find_stale_inspection_ids


@shared_task(name="sdix.worker.healthcheck")
def worker_healthcheck():
    """Small operational task used to verify queue and worker connectivity."""
    return "ok"


@shared_task(name="sdix.inspection.recover_stale")
def recover_stale_inspections_task():
    """Re-dispatch inspections whose worker lease has expired."""
    stale_ids=find_stale_inspection_ids()
    dispatched=0
    for run_id in stale_ids:
        execute_inspection_task.apply_async(args=[str(run_id)],queue="inspections")
        dispatched+=1
    return {"dispatched":dispatched}


@shared_task(
    bind=True,
    name="sdix.inspection.execute",
    acks_late=True,
)
def execute_inspection_task(self, run_id):
    """Execute or safely reclaim a persisted inspection run."""
    run=InspectionRun.objects.filter(pk=run_id).first()
    if run is None:
        return "missing"
    run=execute_inspection(run)
    return run.state
