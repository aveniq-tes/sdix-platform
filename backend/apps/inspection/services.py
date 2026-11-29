from datetime import timedelta
from django.db import transaction
import logging
from django.utils import timezone
from apps.audit.services import record_event
from .models import Finding,InspectionRun
from .inspectors import InspectionError,inspect_artifact

INSPECTOR_NAME='structured-data-inspector'
INSPECTOR_VERSION='0.1.0'
STALE_AFTER=timedelta(minutes=10)
MAX_ATTEMPTS=3
logger=logging.getLogger(__name__)


def execute_inspection(run):
    # A queued run can start immediately. A running run can only be reclaimed
    # after its lease (started_at) is stale, preventing concurrent execution.
    with transaction.atomic():
        locked_run=InspectionRun.objects.select_for_update().get(pk=run.pk)
        now=timezone.now()
        stale_before=now-STALE_AFTER
        reclaimable=(locked_run.state==InspectionRun.State.RUNNING and locked_run.started_at and locked_run.started_at<=stale_before)
        if locked_run.state!=InspectionRun.State.QUEUED and not reclaimable:
            return locked_run
        if locked_run.attempt_count>=MAX_ATTEMPTS:
            locked_run.state=InspectionRun.State.FAILED
            locked_run.error_code='worker_lost_max_attempts'
            locked_run.finished_at=now
            locked_run.save(update_fields=['state','error_code','finished_at'])
            record_event(organization=locked_run.organization,actor=locked_run.requested_by,event_type='inspection.failed',target_type='inspection_run',target_id=locked_run.pk,metadata={'status':'failed','reason':'worker_lost_max_attempts','attempt_count':locked_run.attempt_count})
            return locked_run
        locked_run.state=InspectionRun.State.RUNNING
        locked_run.started_at=now
        locked_run.finished_at=None
        locked_run.error_code=''
        locked_run.attempt_count+=1
        locked_run.inspector_name=INSPECTOR_NAME
        locked_run.inspector_version=INSPECTOR_VERSION
        locked_run.save(update_fields=['state','started_at','finished_at','error_code','attempt_count','inspector_name','inspector_version'])
        run=locked_run

    try:
        summary,raw_findings=inspect_artifact(run.artifact)
        # Findings and completion are committed together. If the worker dies
        # during persistence, the transaction rolls back and recovery is safe.
        with transaction.atomic():
            Finding.objects.bulk_create([Finding(run=run,**item) for item in raw_findings])
            run.summary=summary
            run.state=InspectionRun.State.COMPLETED
            run.finished_at=timezone.now()
            run.save(update_fields=['summary','state','finished_at'])
            record_event(organization=run.organization,actor=run.requested_by,event_type='inspection.completed',target_type='inspection_run',target_id=run.pk,metadata={'status':'completed','finding_count':len(raw_findings),'attempt_count':run.attempt_count})
    except Exception as exc:
        if not isinstance(exc,InspectionError):
            logger.exception('Unexpected inspection failure for run %s',run.pk)
        error_code=str(exc)[:80] if isinstance(exc,InspectionError) else 'inspector_internal_error'
        with transaction.atomic():
            run.state=InspectionRun.State.FAILED
            run.error_code=error_code
            run.finished_at=timezone.now()
            run.save(update_fields=['state','error_code','finished_at'])
            record_event(organization=run.organization,actor=run.requested_by,event_type='inspection.failed',target_type='inspection_run',target_id=run.pk,metadata={'status':'failed','attempt_count':run.attempt_count})
    return run


def find_stale_inspection_ids():
    """Return running jobs whose worker lease expired and can be recovered."""
    stale_before=timezone.now()-STALE_AFTER
    return list(InspectionRun.objects.filter(state=InspectionRun.State.RUNNING,started_at__lte=stale_before).values_list('pk',flat=True))
