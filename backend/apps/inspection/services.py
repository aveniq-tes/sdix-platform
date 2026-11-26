from django.db import transaction
import logging
from django.utils import timezone
from apps.audit.services import record_event
from .models import Finding,InspectionRun
from .inspectors import InspectionError,inspect_artifact

INSPECTOR_NAME='structured-data-inspector'
INSPECTOR_VERSION='0.1.0'
logger=logging.getLogger(__name__)

def execute_inspection(run):
    run.state=InspectionRun.State.RUNNING
    run.started_at=timezone.now()
    run.inspector_name=INSPECTOR_NAME
    run.inspector_version=INSPECTOR_VERSION
    run.save(update_fields=['state','started_at','inspector_name','inspector_version'])
    try:
        summary,raw_findings=inspect_artifact(run.artifact)
        with transaction.atomic():
            Finding.objects.bulk_create([Finding(run=run,**item) for item in raw_findings])
            run.summary=summary
            run.state=InspectionRun.State.COMPLETED
            run.finished_at=timezone.now()
            run.save(update_fields=['summary','state','finished_at'])
            record_event(organization=run.organization,actor=run.requested_by,event_type='inspection.completed',target_type='inspection_run',target_id=run.pk,metadata={'status':'completed','finding_count':len(raw_findings)})
    except Exception as exc:
        if not isinstance(exc,InspectionError):
            logger.exception('Unexpected inspection failure for run %s',run.pk)
        error_code=str(exc)[:80] if isinstance(exc,InspectionError) else 'inspector_internal_error'
        with transaction.atomic():
            run.state=InspectionRun.State.FAILED
            run.error_code=error_code
            run.finished_at=timezone.now()
            run.save(update_fields=['state','error_code','finished_at'])
            record_event(organization=run.organization,actor=run.requested_by,event_type='inspection.failed',target_type='inspection_run',target_id=run.pk,metadata={'status':'failed'})
    return run
