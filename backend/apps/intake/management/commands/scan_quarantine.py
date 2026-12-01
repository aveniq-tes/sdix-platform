import time
import uuid
from datetime import timedelta
from django.utils import timezone
from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction
from apps.audit.services import record_event
from apps.intake.models import Artifact, ArtifactScanOutboxEvent
from apps.intake.scanner import ClamAVScanner,ScannerUnavailable

def process_artifact(artifact_id,scanner=None):
    scanner=scanner or ClamAVScanner()
    with transaction.atomic():
        artifact=Artifact.objects.select_for_update().filter(pk=artifact_id,state__in=[Artifact.State.QUARANTINED,Artifact.State.FAILED]).first()
        if artifact is None:
            return None
        scan_token=uuid.uuid4()
        artifact.state=Artifact.State.SCANNING
        artifact.scan_token=scan_token
        artifact.save(update_fields=['state','scan_token','updated_at'])
        record_event(
            organization=artifact.dataset_version.dataset.organization,
            actor=None,
            event_type='artifact.scan.started',
            target_type='artifact',
            target_id=artifact.pk,
            metadata={'status': 'scanning'},
        )
    try:
        with artifact.file.open('rb') as source:
            result=scanner.scan_stream(source,settings.SDIX_MAX_UPLOAD_BYTES)
        new_state=Artifact.State.CLEAN if result['result']=='clean' else Artifact.State.REJECTED
        version=artifact.dataset_version
        scanner_version=scanner.version()
        if not scanner_version or 'ERROR' in scanner_version.upper():
            raise ScannerUnavailable('ClamAV version could not be verified.')
        with transaction.atomic():
            artifact=Artifact.objects.select_for_update().get(pk=artifact.pk)
            if artifact.state != Artifact.State.SCANNING or artifact.scan_token != scan_token:
                return None
            artifact.state=new_state
            artifact.scan_token=None
            artifact.scanner_name='ClamAV'
            artifact.scanner_version=scanner_version[:80]
            artifact.scan_details={'response':result['response'][:500],'bytes_scanned':result['bytes_scanned'],'result':result['result']}
            artifact.save(update_fields=['state','scan_token','scanner_name','scanner_version','scan_details','updated_at'])
            record_event(organization=version.dataset.organization,actor=None,event_type='artifact.scan.completed',target_type='artifact',target_id=artifact.pk,metadata={'status':new_state})
        return new_state
    except (ScannerUnavailable,OSError,ValueError) as exc:
        with transaction.atomic():
            artifact=Artifact.objects.select_for_update().get(pk=artifact.pk)
            if artifact.state != Artifact.State.SCANNING or artifact.scan_token != scan_token:
                return None
            artifact.state=Artifact.State.FAILED
            artifact.scan_token=None
            artifact.scanner_name='ClamAV'
            artifact.scan_details={'error_type':exc.__class__.__name__}
            artifact.save(update_fields=['state','scan_token','scanner_name','scan_details','updated_at'])
            record_event(organization=artifact.dataset_version.dataset.organization,actor=None,event_type='artifact.scan.failed',target_type='artifact',target_id=artifact.pk,metadata={'status':'failed'})
        return Artifact.State.FAILED

def recover_stale_scans(stale_minutes=15):
    cutoff=timezone.now()-timedelta(minutes=stale_minutes)
    stale_ids=list(Artifact.objects.filter(state=Artifact.State.SCANNING,updated_at__lt=cutoff).values_list('pk',flat=True))
    recovered=0
    for artifact_id in stale_ids:
        with transaction.atomic():
            artifact=Artifact.objects.select_for_update().filter(pk=artifact_id,state=Artifact.State.SCANNING,updated_at__lt=cutoff).first()
            if artifact is None: continue
            artifact.state=Artifact.State.FAILED
            artifact.scan_token=None
            artifact.scan_details={'error_type':'stale_worker_recovery'}
            artifact.save(update_fields=['state','scan_token','scan_details','updated_at'])
            record_event(organization=artifact.dataset_version.dataset.organization,actor=None,event_type='artifact.scan.recovery_scheduled',target_type='artifact',target_id=artifact.pk,metadata={'status':'retry_queued'})
            ArtifactScanOutboxEvent.objects.filter(artifact=artifact).update(
                status=ArtifactScanOutboxEvent.Status.PENDING,
                dispatching_at=None,
                next_attempt_at=timezone.now(),
                published_at=None,
                last_error='stale_scan_recovered',
            )
            recovered+=1
    # A dispatcher can crash after committing its reservation but before
    # invoking the on-commit broker callback. Reclaim only reservations whose
    # lease has expired; the callback itself is fenced by the DISPATCHING state.
    stale_dispatches = list(
        ArtifactScanOutboxEvent.objects.filter(
            status=ArtifactScanOutboxEvent.Status.DISPATCHING,
            dispatching_at__lt=cutoff,
        ).values_list("pk", flat=True)
    )
    for event_id in stale_dispatches:
        with transaction.atomic():
            event = (
                ArtifactScanOutboxEvent.objects.select_for_update()
                .select_related("artifact__dataset_version__dataset")
                .filter(
                    pk=event_id,
                    status=ArtifactScanOutboxEvent.Status.DISPATCHING,
                    dispatching_at__lt=cutoff,
                )
                .first()
            )
            if event is None:
                continue
            event.status = ArtifactScanOutboxEvent.Status.PENDING
            event.dispatching_at = None
            event.next_attempt_at = timezone.now()
            event.last_error = "stale_dispatch_recovered"
            event.save(
                update_fields=[
                    "status",
                    "dispatching_at",
                    "next_attempt_at",
                    "last_error",
                ]
            )
            record_event(
                organization=event.artifact.dataset_version.dataset.organization,
                actor=None,
                event_type="artifact.scan.dispatch_recovery_scheduled",
                target_type="artifact",
                target_id=event.artifact_id,
                metadata={"status": "retry_queued"},
            )
            recovered += 1
    return recovered

class Command(BaseCommand):
    help='Scan private quarantine artifacts using a ClamAV daemon. Fails closed.'
    def add_arguments(self,parser):
        parser.add_argument('--once',action='store_true',help='Process one batch and exit.')
        parser.add_argument('--batch-size',type=int,default=10)
        parser.add_argument('--poll-seconds',type=float,default=5)
        parser.add_argument('--retry-failed',action='store_true',help='Retry artifacts in failed state.')
        parser.add_argument('--stale-minutes',type=int,default=15)
    def handle(self,*args,**options):
        batch=max(1,min(options['batch_size'],100))
        while True:
            recovered=recover_stale_scans(options['stale_minutes'])
            if recovered:
                self.stdout.write(f'Recovered {recovered} stale scans.')
            states=[Artifact.State.QUARANTINED]
            if options['retry_failed']:
                states.append(Artifact.State.FAILED)
            ids=list(Artifact.objects.filter(state__in=states).order_by('created_at').values_list('pk',flat=True)[:batch])
            if not ids:
                if options['once']:
                    self.stdout.write('No quarantine artifacts to scan.')
                    return
                time.sleep(max(1,options['poll_seconds']))
                continue
            for artifact_id in ids:
                state=process_artifact(artifact_id)
                self.stdout.write(f'{artifact_id}: {state}')
            if options['once']:
                return
