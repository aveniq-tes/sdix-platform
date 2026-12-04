from datetime import timedelta
from django.db import transaction
import logging
import uuid
from django.utils import timezone
from apps.audit.services import record_event
from .models import Finding,InspectionRun,finding_identity_key
from apps.intake.models import Artifact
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
        locked_run.lease_token=uuid.uuid4()
        locked_run.inspector_name=INSPECTOR_NAME
        locked_run.inspector_version=INSPECTOR_VERSION
        locked_run.save(update_fields=['state','started_at','finished_at','error_code','attempt_count','lease_token','inspector_name','inspector_version'])
        run=locked_run
        claimed_started_at=locked_run.started_at
        claimed_attempt_count=locked_run.attempt_count
        claimed_lease_token=locked_run.lease_token
        if (
            locked_run.artifact_storage_key
            and locked_run.artifact_storage_key!=locked_run.artifact.file.name
        ):
            locked_run.state=InspectionRun.State.FAILED
            locked_run.error_code='artifact_identity_changed'
            locked_run.finished_at=now
            locked_run.save(update_fields=['state','error_code','finished_at'])
            record_event(organization=locked_run.organization,actor=locked_run.requested_by,event_type='inspection.failed',target_type='inspection_run',target_id=locked_run.pk,metadata={'status':'failed','reason':'artifact_identity_changed','attempt_count':locked_run.attempt_count})
            return locked_run
        if (
            locked_run.artifact_checksum_sha256
            and locked_run.artifact_checksum_sha256!=locked_run.artifact.checksum_sha256
        ):
            locked_run.state=InspectionRun.State.FAILED
            locked_run.error_code='artifact_identity_changed'
            locked_run.finished_at=now
            locked_run.save(update_fields=['state','error_code','finished_at'])
            record_event(organization=locked_run.organization,actor=locked_run.requested_by,event_type='inspection.failed',target_type='inspection_run',target_id=locked_run.pk,metadata={'status':'failed','reason':'artifact_identity_changed','attempt_count':locked_run.attempt_count})
            return locked_run
        if (
            locked_run.artifact_byte_size is not None
            and locked_run.artifact_byte_size!=locked_run.artifact.byte_size
        ):
            locked_run.state=InspectionRun.State.FAILED
            locked_run.error_code='artifact_identity_changed'
            locked_run.finished_at=now
            locked_run.save(update_fields=['state','error_code','finished_at'])
            record_event(organization=locked_run.organization,actor=locked_run.requested_by,event_type='inspection.failed',target_type='inspection_run',target_id=locked_run.pk,metadata={'status':'failed','reason':'artifact_identity_changed','attempt_count':locked_run.attempt_count})
            return locked_run

    try:
        summary,raw_findings=inspect_artifact(run.artifact)
        # Findings and completion are committed together. If the worker dies
        # during persistence, the transaction rolls back and recovery is safe.
        with transaction.atomic():
            fenced_run=InspectionRun.objects.select_for_update().get(pk=run.pk)
            if (
                fenced_run.state!=InspectionRun.State.RUNNING
                or fenced_run.started_at!=claimed_started_at
                or fenced_run.attempt_count!=claimed_attempt_count
                or fenced_run.lease_token!=claimed_lease_token
            ):
                return fenced_run
            fenced_artifact=Artifact.objects.select_for_update().get(pk=fenced_run.artifact_id)
            if (
                fenced_artifact.file.name!=fenced_run.artifact_storage_key
                or fenced_artifact.checksum_sha256!=fenced_run.artifact_checksum_sha256
                or fenced_artifact.byte_size!=fenced_run.artifact_byte_size
                or fenced_artifact.state!=Artifact.State.CLEAN
            ):
                fenced_run.state=InspectionRun.State.FAILED
                fenced_run.error_code='artifact_identity_changed'
                fenced_run.finished_at=timezone.now()
                fenced_run.save(update_fields=['state','error_code','finished_at'])
                record_event(organization=fenced_run.organization,actor=fenced_run.requested_by,event_type='inspection.failed',target_type='inspection_run',target_id=fenced_run.pk,metadata={'status':'failed','reason':'artifact_identity_changed','attempt_count':fenced_run.attempt_count})
                return fenced_run
            unique_findings={}
            for item in raw_findings:
                identity_key=finding_identity_key(
                    code=item["code"],category=item["category"],locator=item.get("locator") or {},
                )
                unique_findings.setdefault(identity_key,item)
            Finding.objects.bulk_create([
                Finding(run=fenced_run,identity_key=identity_key,**item)
                for identity_key,item in unique_findings.items()
            ], ignore_conflicts=True)
            fenced_run.summary=summary
            fenced_run.verified_sha256=summary["verified_sha256"]
            fenced_run.verified_byte_size=summary["verified_byte_size"]
            if (
                summary["verified_sha256"]!=fenced_artifact.checksum_sha256
                or summary["verified_byte_size"]!=fenced_artifact.byte_size
            ):
                fenced_run.state=InspectionRun.State.FAILED
                fenced_run.error_code='artifact_identity_changed'
                fenced_run.finished_at=timezone.now()
                fenced_run.save(update_fields=['state','error_code','finished_at'])
                record_event(organization=fenced_run.organization,actor=fenced_run.requested_by,event_type='inspection.failed',target_type='inspection_run',target_id=fenced_run.pk,metadata={'status':'failed','reason':'artifact_identity_changed','attempt_count':fenced_run.attempt_count})
                return fenced_run
            fenced_run.state=InspectionRun.State.COMPLETED
            fenced_run.finished_at=timezone.now()
            fenced_run.save(update_fields=['summary','verified_sha256','verified_byte_size','state','finished_at'])
            record_event(organization=fenced_run.organization,actor=fenced_run.requested_by,event_type='inspection.completed',target_type='inspection_run',target_id=fenced_run.pk,metadata={'status':'completed','finding_count':len(unique_findings),'attempt_count':fenced_run.attempt_count})
            run=fenced_run
    except Exception as exc:
        if not isinstance(exc,InspectionError):
            logger.exception('Unexpected inspection failure for run %s',run.pk)
        error_code=str(exc)[:80] if isinstance(exc,InspectionError) else 'inspector_internal_error'
        with transaction.atomic():
            fenced_run=InspectionRun.objects.select_for_update().get(pk=run.pk)
            if (
                fenced_run.state!=InspectionRun.State.RUNNING
                or fenced_run.started_at!=claimed_started_at
                or fenced_run.attempt_count!=claimed_attempt_count
                or fenced_run.lease_token!=claimed_lease_token
            ):
                return fenced_run
            fenced_run.state=InspectionRun.State.FAILED
            fenced_run.error_code=error_code
            fenced_run.finished_at=timezone.now()
            fenced_run.save(update_fields=['state','error_code','finished_at'])
            record_event(organization=fenced_run.organization,actor=fenced_run.requested_by,event_type='inspection.failed',target_type='inspection_run',target_id=fenced_run.pk,metadata={'status':'failed','attempt_count':fenced_run.attempt_count})
            run=fenced_run
    return run


def find_stale_inspection_ids():
    """Return running jobs whose worker lease expired and can be recovered."""
    stale_before=timezone.now()-STALE_AFTER
    return list(InspectionRun.objects.filter(state=InspectionRun.State.RUNNING,started_at__lte=stale_before).values_list('pk',flat=True))
