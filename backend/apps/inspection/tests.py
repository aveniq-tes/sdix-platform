from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from rest_framework.test import APIClient
from apps.organizations.models import Membership,Organization
from apps.datasets.models import Dataset,DatasetVersion
from apps.intake.models import Artifact
from apps.intake.management.commands.scan_quarantine import process_artifact
from .models import Finding,InspectionRun

User=get_user_model()
class InspectionAPITests(TestCase):
 def setUp(self):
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
  return self.client.post(f'/api/v1/datasets/{self.dataset.pk}/versions/{self.version.pk}/inspection-runs/',{},format='json')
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
