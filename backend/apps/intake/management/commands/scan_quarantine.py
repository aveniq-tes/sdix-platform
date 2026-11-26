import time
from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction
from apps.audit.services import record_event
from apps.intake.models import Artifact
from apps.intake.scanner import ClamAVScanner,ScannerUnavailable

def process_artifact(artifact_id,scanner=None):
    scanner=scanner or ClamAVScanner()
    with transaction.atomic():
        artifact=Artifact.objects.select_for_update().filter(pk=artifact_id,state__in=[Artifact.State.QUARANTINED,Artifact.State.FAILED]).first()
        if artifact is None:
            return None
        artifact.state=Artifact.State.SCANNING
        artifact.save(update_fields=['state','updated_at'])
    try:
        with artifact.file.open('rb') as source:
            result=scanner.scan_stream(source,settings.SDIX_MAX_UPLOAD_BYTES)
        new_state=Artifact.State.CLEAN if result['result']=='clean' else Artifact.State.REJECTED
        version=artifact.dataset_version
        artifact.state=new_state
        artifact.scanner_name='ClamAV'
        artifact.scanner_version=scanner.version()[:80]
        artifact.scan_details={'response':result['response'][:500],'bytes_scanned':result['bytes_scanned'],'result':result['result']}
        artifact.save(update_fields=['state','scanner_name','scanner_version','scan_details','updated_at'])
        record_event(organization=version.dataset.organization,actor=None,event_type='artifact.scan.completed',target_type='artifact',target_id=artifact.pk,metadata={'status':new_state})
        return new_state
    except (ScannerUnavailable,OSError,ValueError) as exc:
        artifact.state=Artifact.State.FAILED
        artifact.scanner_name='ClamAV'
        artifact.scan_details={'error_type':exc.__class__.__name__}
        artifact.save(update_fields=['state','scanner_name','scan_details','updated_at'])
        record_event(organization=artifact.dataset_version.dataset.organization,actor=None,event_type='artifact.scan.failed',target_type='artifact',target_id=artifact.pk,metadata={'status':'failed'})
        return Artifact.State.FAILED

class Command(BaseCommand):
    help='Scan private quarantine artifacts using a ClamAV daemon. Fails closed.'
    def add_arguments(self,parser):
        parser.add_argument('--once',action='store_true',help='Process one batch and exit.')
        parser.add_argument('--batch-size',type=int,default=10)
        parser.add_argument('--poll-seconds',type=float,default=5)
        parser.add_argument('--retry-failed',action='store_true',help='Retry artifacts in failed state.')
    def handle(self,*args,**options):
        batch=max(1,min(options['batch_size'],100))
        while True:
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
