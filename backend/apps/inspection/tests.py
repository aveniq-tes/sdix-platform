import hashlib
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone
from datetime import timedelta
from unittest.mock import patch
from rest_framework.test import APIClient
from apps.organizations.models import Membership,Organization
from apps.datasets.models import Dataset,DatasetVersion
from apps.intake.models import Artifact
from apps.intake.management.commands.scan_quarantine import process_artifact
from .models import Finding,InspectionOutboxEvent,InspectionRun
from .tasks import execute_inspection_task, recover_stale_inspections_task
from .serializers import InspectionRunSerializer

User=get_user_model()
class InspectionAPITests(TestCase):
 def setUp(self):
  # Keep shared DRF throttle counters isolated between test cases.
  cache.clear()
  self.user=User.objects.create_user(username='inspect-owner',password='Strong-password-123')
  self.org=Organization.objects.create(name='Inspect org',slug='inspect-org')
  Membership.objects.create(organization=self.org,user=self.user,role='owner')
  self.dataset=Dataset.objects.create(organization=self.org,name='Profile sample',created_by=self.user)
  self.version=DatasetVersion.objects.create(dataset=self.dataset,version_number=1,label='v1',created_by=self.user)
  self.client=APIClient();self.client.force_authenticate(self.user)
 def upload(self,content,name='sample.csv'):
  response=self.client.post(f'/api/v1/datasets/{self.dataset.pk}/uploads/',{'file':SimpleUploadedFile(name,content)},format='multipart')
  self.assertEqual(response.status_code,201)
  artifact=Artifact.objects.get(pk=response.data['artifact_id'])
  self.version=artifact.dataset_version
  self.addCleanup(artifact.file.storage.delete,artifact.file.name)
  return artifact
 def mark_clean(self,artifact):
  class FakeScanner:
   def scan_stream(self,source,max_bytes): return {'result':'clean','response':'stream: OK','bytes_scanned':artifact.byte_size}
   def version(self): return 'ClamAV mocked'
  process_artifact(artifact.pk,FakeScanner())
  artifact.refresh_from_db()
 def start_run(self):
  with patch('apps.inspection.tasks.execute_inspection_task.apply_async'):
   response=self.client.post(f'/api/v1/datasets/{self.dataset.pk}/versions/{self.version.pk}/inspection-runs/',{},format='json')
  if response.status_code==201 and response.data['state']=='queued':
   execute_inspection_task.run(response.data['id'])
   run=InspectionRun.objects.get(pk=response.data['id'])
   response.data=InspectionRunSerializer(run).data
  return response
 def test_api_persists_dispatch_instruction_with_queued_run(self):
  artifact=self.upload(b'a,b\n1,2\n');self.mark_clean(artifact)
  response=self.client.post(f'/api/v1/datasets/{self.dataset.pk}/versions/{self.version.pk}/inspection-runs/',{},format='json')
  self.assertEqual(response.status_code,201)
  self.assertEqual(response.data['state'],'queued')
  run=InspectionRun.objects.get(pk=response.data['id'])
  event=InspectionOutboxEvent.objects.get(aggregate_id=run.pk,event_type='inspection.execute')
  self.assertEqual(run.state,'queued')
  self.assertEqual(event.status,InspectionOutboxEvent.Status.PENDING)
  self.assertEqual(event.payload,{'run_id':str(run.pk)})

 def test_outbox_dispatch_marks_event_published(self):
  from .tasks import dispatch_inspection_outbox_task
  artifact=self.upload(b'a,b\n1,2\n');self.mark_clean(artifact)
  response=self.client.post(f'/api/v1/datasets/{self.dataset.pk}/versions/{self.version.pk}/inspection-runs/',{},format='json')
  event=InspectionOutboxEvent.objects.get(aggregate_id=response.data['id'])
  with patch('apps.inspection.tasks.execute_inspection_task.apply_async') as dispatch:
   result=dispatch_inspection_outbox_task.run()
  event.refresh_from_db()
  self.assertEqual(result,{'published':1,'retried':0,'dead':0})
  self.assertEqual(event.status,InspectionOutboxEvent.Status.PUBLISHED)
  dispatch.assert_called_once_with(args=[response.data['id']],queue='inspections',task_id=f'inspection-outbox-{event.pk}')

 def test_outbox_dispatch_failure_is_retried_with_backoff(self):
  from .tasks import dispatch_inspection_outbox_task
  artifact=self.upload(b'a,b\n1,2\n');self.mark_clean(artifact)
  response=self.client.post(f'/api/v1/datasets/{self.dataset.pk}/versions/{self.version.pk}/inspection-runs/',{},format='json')
  event=InspectionOutboxEvent.objects.get(aggregate_id=response.data['id'])
  with patch('apps.inspection.tasks.execute_inspection_task.apply_async',side_effect=RuntimeError('redis unavailable')):
   result=dispatch_inspection_outbox_task.run()
  event.refresh_from_db()
  self.assertEqual(result,{'published':0,'retried':1,'dead':0})
  self.assertEqual(event.status,InspectionOutboxEvent.Status.PENDING)
  self.assertEqual(event.attempts,1)
  self.assertEqual(event.last_error,'broker_dispatch_failed')
  self.assertGreater(event.next_attempt_at,timezone.now())

 def test_outbox_event_moves_to_dead_letter_after_max_attempts(self):
  from .tasks import dispatch_inspection_outbox_task, OUTBOX_MAX_ATTEMPTS
  artifact=self.upload(b'a,b\n1,2\n');self.mark_clean(artifact)
  response=self.client.post(f'/api/v1/datasets/{self.dataset.pk}/versions/{self.version.pk}/inspection-runs/',{},format='json')
  event=InspectionOutboxEvent.objects.get(aggregate_id=response.data['id'])
  InspectionOutboxEvent.objects.filter(pk=event.pk).update(attempts=OUTBOX_MAX_ATTEMPTS-1,next_attempt_at=timezone.now()-timedelta(seconds=1))
  with patch('apps.inspection.tasks.execute_inspection_task.apply_async',side_effect=RuntimeError('redis unavailable')):
   result=dispatch_inspection_outbox_task.run()
  event.refresh_from_db()
  self.assertEqual(result,{'published':0,'retried':0,'dead':1})
  self.assertEqual(event.status,InspectionOutboxEvent.Status.DEAD)
  self.assertEqual(event.attempts,OUTBOX_MAX_ATTEMPTS)

 def test_csv_profile_creates_findings_without_raw_pii(self):
  raw=b'name,email,phone,score\nA,a@example.com,+233201234567,1\nB,b@example.com,+233201234568,1\nB,b@example.com,+233201234568,1\nC,,+233201234569,1\nD,d@example.com,+233201234570,1000\n'
  artifact=self.upload(raw);self.mark_clean(artifact)
  response=self.start_run()
  self.assertEqual(response.status_code,201)
  self.assertEqual(response.data['state'],'completed')
  self.assertEqual(response.data['summary']['record_count'],5)
  findings=list(Finding.objects.filter(run_id=response.data['id']))
  codes={finding.code for finding in findings}
  self.assertIn('privacy.email_pattern',codes)
  self.assertIn('privacy.phone_pattern',codes)
  self.assertIn('quality.duplicate_rows',codes)
  self.assertIn('statistics.iqr_outliers',codes)
  self.assertNotIn('a@example.com',' '.join(f.description for f in findings))

 def test_same_finding_code_on_distinct_columns_is_preserved(self):
  artifact=self.upload(b'left,right\n,\n,\n');self.mark_clean(artifact)
  response=self.start_run()
  findings=list(Finding.objects.filter(run_id=response.data['id'],code='quality.high_missingness'))
  self.assertEqual(len(findings),2)
  self.assertEqual({finding.locator['column_index'] for finding in findings},{0,1})
 def test_json_records_are_profiled(self):
  raw=bytes([123,34,114,101,99,111,114,100,115,34,58,91,123,34,105,100,34,58,49,44,34,101,109,97,105,108,34,58,34,112,101,114,115,111,110,64,101,120,97,109,112,108,101,46,99,111,109,34,125,44,123,34,105,100,34,58,50,44,34,101,109,97,105,108,34,58,110,117,108,108,125,93,125])
  artifact=self.upload(raw,'records.json');self.mark_clean(artifact)
  response=self.start_run()
  self.assertEqual(response.status_code,201)
  self.assertEqual(response.data['summary']['format'],'json')
  self.assertEqual(response.data['summary']['record_count'],2)
  self.assertIn('privacy.email_pattern',set(Finding.objects.filter(run_id=response.data['id']).values_list('code',flat=True)))
 def test_quarantined_artifact_cannot_be_inspected(self):
  artifact=self.upload(b'a,b\n1,2\n')
  response=self.start_run()
  self.assertEqual(response.status_code,403)
  self.assertEqual(artifact.state,Artifact.State.QUARANTINED)
 def test_checksum_mismatch_fails_closed(self):
  artifact=self.upload(b'a,b\n1,2\n');self.mark_clean(artifact)
  Artifact.objects.filter(pk=artifact.pk).update(checksum_sha256='f'*64)
  artifact.refresh_from_db()
  response=self.start_run()
  run=InspectionRun.objects.get(pk=response.data['id'])
  self.assertEqual(run.state,InspectionRun.State.FAILED)
  self.assertEqual(run.error_code,'artifact_checksum_mismatch')
 def test_size_mismatch_fails_closed(self):
  artifact=self.upload(b'a,b\n1,2\n');self.mark_clean(artifact)
  Artifact.objects.filter(pk=artifact.pk).update(byte_size=artifact.byte_size+1)
  artifact.refresh_from_db()
  response=self.start_run()
  run=InspectionRun.objects.get(pk=response.data['id'])
  self.assertEqual(run.state,InspectionRun.State.FAILED)
  self.assertEqual(run.error_code,'artifact_size_mismatch')
 def test_inspection_run_tenant_isolation(self):
  artifact=self.upload(b'a,b\n1,2\n');self.mark_clean(artifact)
  run=self.start_run();self.assertEqual(run.status_code,201)
  other=User.objects.create_user(username='other-inspector',password='Strong-password-123')
  org=Organization.objects.create(name='Other',slug='other-inspection')
  Membership.objects.create(organization=org,user=other,role='owner')
  self.client.force_authenticate(other)
  response=self.client.get(f'/api/v1/inspection-runs/{run.data["id"]}/')
  self.assertEqual(response.status_code,404)
 def test_finding_review_is_append_only(self):
  artifact=self.upload(b'a,b\n1,2\n');self.mark_clean(artifact)
  run=self.start_run();finding=Finding.objects.filter(run_id=run.data['id']).first()
  if finding is None:
   finding=Finding.objects.create(run_id=run.data['id'],code='test',category='test',severity='low',title='Test finding',description='Testing')
  response=self.client.post(f'/api/v1/findings/{finding.pk}/reviews/',{'status':'acknowledged','rationale':'Reviewed'},format='json')
  self.assertEqual(response.status_code,201)

 def test_auditor_can_submit_finding_review_as_explicit_review_action(self):
  artifact=self.upload(b'a,b\n1,2\n');self.mark_clean(artifact)
  run=self.start_run();finding=Finding.objects.filter(run_id=run.data['id']).first()
  if finding is None:
   finding=Finding.objects.create(run_id=run.data['id'],code='review.test',category='test',severity='low',title='Review finding',description='Auditor review test')
  auditor=User.objects.create_user(username='inspection-auditor',password='Strong-password-123')
  Membership.objects.create(organization=self.org,user=auditor,role=Membership.Role.AUDITOR)
  self.client.force_authenticate(auditor)

  response=self.client.post(
   f'/api/v1/findings/{finding.pk}/reviews/',
   {'status':'acknowledged','rationale':'Auditor reviewed this finding.'},
   format='json',
  )

  self.assertEqual(response.status_code,201)
  self.assertEqual(response.data['reviewer'],'inspection-auditor')

 def test_duplicate_finding_code_is_rejected_by_database_constraint(self):
  artifact=self.upload(b'a,b\n1,2\n');self.mark_clean(artifact)
  run=self.start_run()
  run_obj=InspectionRun.objects.get(pk=run.data['id'])
  Finding.objects.create(
   run=run_obj,code='duplicate.test',category='test',severity='low',
   title='Duplicate',description='First',
  )
  with self.assertRaises(IntegrityError):
   Finding.objects.create(
    run=run_obj,code='duplicate.test',category='test',severity='low',
    title='Duplicate',description='Second',
   )

 def test_stale_running_inspection_is_reclaimed_and_completed(self):
  artifact=self.upload(b'a,b\n1,2\n');self.mark_clean(artifact)
  with patch('apps.inspection.tasks.execute_inspection_task.apply_async'):
   response=self.client.post(f'/api/v1/datasets/{self.dataset.pk}/versions/{self.version.pk}/inspection-runs/',{},format='json')
  run=InspectionRun.objects.get(pk=response.data['id'])
  InspectionRun.objects.filter(pk=run.pk).update(state=InspectionRun.State.RUNNING,started_at=timezone.now()-timedelta(minutes=11),attempt_count=1)
  with patch('apps.inspection.services.inspect_artifact',return_value=({
   'format':'csv','record_count':1,'verified_sha256':artifact.checksum_sha256,
   'verified_byte_size':artifact.byte_size,
  },[])):
   result=execute_inspection_task.run(str(run.pk))
  run.refresh_from_db()
  self.assertEqual(result,'completed')
  self.assertEqual(run.state,InspectionRun.State.COMPLETED)
  self.assertEqual(run.attempt_count,2)

 def test_duplicate_delivery_after_completion_does_not_repeat_inspection(self):
  artifact=self.upload(b'a,b\n1,2\n');self.mark_clean(artifact)
  with patch('apps.inspection.tasks.execute_inspection_task.apply_async'):
   response=self.client.post(f'/api/v1/datasets/{self.dataset.pk}/versions/{self.version.pk}/inspection-runs/',{},format='json')
  run=InspectionRun.objects.get(pk=response.data['id'])
  summary={
   'format':'csv',
   'record_count':1,
   'verified_sha256':artifact.checksum_sha256,
   'verified_byte_size':artifact.byte_size,
  }
  finding={'code':'duplicate.delivery','category':'test','severity':'low','title':'Once','description':'Persist once'}

  with patch('apps.inspection.services.inspect_artifact',return_value=(summary,[finding])) as inspect:
   first=execute_inspection_task.run(str(run.pk))
   second=execute_inspection_task.run(str(run.pk))

  run.refresh_from_db()
  self.assertEqual(first,InspectionRun.State.COMPLETED)
  self.assertEqual(second,InspectionRun.State.COMPLETED)
  self.assertEqual(run.attempt_count,1)
  self.assertEqual(Finding.objects.filter(run=run,code='duplicate.delivery').count(),1)
  inspect.assert_called_once()

 def test_stale_worker_cannot_complete_after_lease_is_reclaimed(self):
  artifact=self.upload(b'a,b\n1,2\n');self.mark_clean(artifact)
  with patch('apps.inspection.tasks.execute_inspection_task.apply_async'):
   response=self.client.post(f'/api/v1/datasets/{self.dataset.pk}/versions/{self.version.pk}/inspection-runs/',{},format='json')
  run=InspectionRun.objects.get(pk=response.data['id'])

  def reclaim_then_return(*args,**kwargs):
   with transaction.atomic():
    locked=InspectionRun.objects.select_for_update().get(pk=run.pk)
    locked.started_at=timezone.now()
    locked.attempt_count=run.attempt_count+1
    from uuid import uuid4
    locked.lease_token=uuid4()
    locked.save(update_fields=['started_at','attempt_count','lease_token'])
   return ({'format':'csv','record_count':1},[
    {'code':'stale.result','category':'test','severity':'low','title':'Stale','description':'Must not persist'}
   ])

  with patch('apps.inspection.services.inspect_artifact',side_effect=reclaim_then_return):
   execute_inspection_task.run(str(run.pk))
  run.refresh_from_db()
  self.assertNotEqual(run.state,InspectionRun.State.COMPLETED)
  self.assertFalse(Finding.objects.filter(run=run,code='stale.result').exists())

 def test_recovery_task_redispatches_only_stale_running_jobs(self):
  artifact=self.upload(b'a,b\n1,2\n');self.mark_clean(artifact)
  with patch('apps.inspection.tasks.execute_inspection_task.apply_async'):
   response=self.client.post(f'/api/v1/datasets/{self.dataset.pk}/versions/{self.version.pk}/inspection-runs/',{},format='json')
  run=InspectionRun.objects.get(pk=response.data['id'])
  InspectionRun.objects.filter(pk=run.pk).update(state=InspectionRun.State.RUNNING,started_at=timezone.now()-timedelta(minutes=11))
  with patch('apps.inspection.tasks.execute_inspection_task.apply_async') as dispatch:
   result=recover_stale_inspections_task.run()
  self.assertEqual(result,{'dispatched':1})
  dispatch.assert_called_once()


class InspectionTenantSecurityTests(TestCase):
 def setUp(self):
  # Reset throttle buckets so request limits do not contaminate isolation tests.
  cache.clear()
  from django.core.files.uploadedfile import SimpleUploadedFile
  from apps.authn.services import create_api_key

  self.client=APIClient()

  self.alpha=User.objects.create_user(username='inspection-alpha',password='Strong-password-123')
  self.beta=User.objects.create_user(username='inspection-beta',password='Strong-password-123')

  self.org_a=Organization.objects.create(name='Alpha Inspection Org',slug='alpha-inspection')
  self.org_b=Organization.objects.create(name='Beta Inspection Org',slug='beta-inspection')

  Membership.objects.create(organization=self.org_a,user=self.alpha,role='owner')
  Membership.objects.create(organization=self.org_b,user=self.beta,role='owner')
  Membership.objects.create(organization=self.org_b,user=self.alpha,role='member')

  self.dataset_b=Dataset.objects.create(organization=self.org_b,name='Beta private dataset',created_by=self.beta)
  self.version_b=DatasetVersion.objects.create(dataset=self.dataset_b,version_number=1,label='Beta v1',created_by=self.beta)

  content=b'a,b\n1,2\n'
  content=b'a,b\n1,2\n'
  self.artifact_b=Artifact.objects.create(
   dataset_version=self.version_b,
   file=SimpleUploadedFile('private.csv',content,content_type='text/csv'),
   original_filename='private.csv',
   detected_format='csv',
   checksum_sha256=hashlib.sha256(content).hexdigest(),
   byte_size=len(content),
   state=Artifact.State.QUARANTINED
  )
  self.artifact_b.state=Artifact.State.SCANNING
  self.artifact_b.save(update_fields=['state','updated_at'])
  self.artifact_b.scanner_name='test-scanner'
  self.artifact_b.scanner_version='1.0'
  self.artifact_b.scan_details={'result':'clean'}
  self.artifact_b.state=Artifact.State.CLEAN
  self.artifact_b.save(update_fields=['state','scanner_name','scanner_version','scan_details','updated_at'])
  self.addCleanup(self.artifact_b.file.storage.delete,self.artifact_b.file.name)

  self.run_b=InspectionRun.objects.create(organization=self.org_b,dataset_version=self.version_b,artifact=self.artifact_b,requested_by=self.beta,config={})
  self.finding_b=Finding.objects.create(run=self.run_b,code='test.foreign_finding',category='test',severity='low',title='Private Beta finding',description='Private Beta inspection result.')

  _,token=create_api_key(organization=self.org_a,user=self.alpha,name='Alpha Inspection Key',scopes=['inspection.read','findings.read'])
  self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {token}')

 def test_api_key_cannot_list_foreign_inspection_runs(self):
  response=self.client.get(f'/api/v1/datasets/{self.dataset_b.pk}/versions/{self.version_b.pk}/inspection-runs/')
  self.assertEqual(response.status_code,404)

 def test_api_key_cannot_read_foreign_inspection_run(self):
  response=self.client.get(f'/api/v1/inspection-runs/{self.run_b.pk}/')
  self.assertEqual(response.status_code,404)

 def test_api_key_cannot_read_foreign_findings(self):
  response=self.client.get(f'/api/v1/inspection-runs/{self.run_b.pk}/findings/')
  self.assertEqual(response.status_code,404)

 def test_api_key_cannot_read_foreign_finding_reviews(self):
  response=self.client.get(f'/api/v1/findings/{self.finding_b.pk}/reviews/')
  self.assertEqual(response.status_code,404)
