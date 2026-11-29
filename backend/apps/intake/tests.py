import hashlib
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from rest_framework.test import APIClient
from apps.organizations.models import Membership,Organization
from apps.datasets.models import Dataset
from .models import Artifact

User=get_user_model()
class IntakeTests(TestCase):
 def setUp(self):
  self.client=APIClient()
  self.user=User.objects.create_user(username='uploader',password='Strong-password-123')
  self.org=Organization.objects.create(name='Upload lab',slug='upload-lab')
  Membership.objects.create(organization=self.org,user=self.user,role='owner')
  self.dataset=Dataset.objects.create(organization=self.org,name='Demo dataset',created_by=self.user)
  self.client.force_authenticate(self.user)
 def test_csv_upload_quarantines_and_hashes(self):
  raw=b'name,value\nalpha,1\nbeta,2\n'
  file=SimpleUploadedFile('sample.csv',raw,content_type='text/csv')
  response=self.client.post(f'/api/v1/datasets/{self.dataset.pk}/uploads/',{'file':file},format='multipart')
  self.assertEqual(response.status_code,201)
  self.assertEqual(response.data['state'],'quarantined')
  self.assertEqual(response.data['sha256'],hashlib.sha256(raw).hexdigest())
  artifact=Artifact.objects.get(pk=response.data['artifact_id'])
  self.assertEqual(artifact.file.name.split('/')[-1].split('.')[0].isalnum(),True)
  with self.assertRaises(ValueError): artifact.file.storage.url(artifact.file.name)
  self.addCleanup(artifact.file.storage.delete,artifact.file.name)
  version=artifact.dataset_version
  self.assertEqual(version.checksum_sha256,response.data['sha256'])
  self.assertEqual(version.byte_size,len(raw))
 def test_scan_worker_marks_clean_result(self):
  raw=b'a,b\n1,2\n'
  file=SimpleUploadedFile('clean.csv',raw)
  response=self.client.post(f'/api/v1/datasets/{self.dataset.pk}/uploads/',{'file':file},format='multipart')
  artifact=Artifact.objects.get(pk=response.data['artifact_id'])
  self.addCleanup(artifact.file.storage.delete,artifact.file.name)
  from .management.commands.scan_quarantine import process_artifact
  class FakeScanner:
   def scan_stream(self,source,max_bytes): return {'result':'clean','response':'stream: OK','bytes_scanned':len(raw)}
   def version(self): return 'ClamAV test build'
  state=process_artifact(artifact.pk,FakeScanner())
  artifact.refresh_from_db()
  self.assertEqual(state,Artifact.State.CLEAN)
  self.assertEqual(artifact.state,Artifact.State.CLEAN)
 def test_scan_worker_rejects_infected_result(self):
  file=SimpleUploadedFile('infected.txt',b'infected content')
  response=self.client.post(f'/api/v1/datasets/{self.dataset.pk}/uploads/',{'file':file},format='multipart')
  artifact=Artifact.objects.get(pk=response.data['artifact_id'])
  self.addCleanup(artifact.file.storage.delete,artifact.file.name)
  from .management.commands.scan_quarantine import process_artifact
  class FakeScanner:
   def scan_stream(self,source,max_bytes): return {'result':'infected','response':'stream: test FOUND','bytes_scanned':15}
   def version(self): return 'ClamAV test build'
  state=process_artifact(artifact.pk,FakeScanner())
  artifact.refresh_from_db()
  self.assertEqual(state,Artifact.State.REJECTED)
  self.assertEqual(artifact.state,Artifact.State.REJECTED)
 def test_json_upload_is_accepted_into_quarantine(self):
  file=SimpleUploadedFile('records.json',b'{"records":[{"x":1}]}',content_type='application/json')
  response=self.client.post(f'/api/v1/datasets/{self.dataset.pk}/uploads/',{'file':file},format='multipart')
  self.assertEqual(response.status_code,201)
  self.assertEqual(response.data['format'],'json')
  artifact=Artifact.objects.get(pk=response.data['artifact_id'])
  self.addCleanup(artifact.file.storage.delete,artifact.file.name)
 def test_rejects_invalid_utf8_text(self):
  bad=SimpleUploadedFile('invalid.txt',b'hello\xff')
  response=self.client.post(f'/api/v1/datasets/{self.dataset.pk}/uploads/',{'file':bad},format='multipart')
  self.assertEqual(response.status_code,400)
 def test_rejects_unapproved_extension(self):
  file=SimpleUploadedFile('script.py',b'print(1)',content_type='text/plain')
  response=self.client.post(f'/api/v1/datasets/{self.dataset.pk}/uploads/',{'file':file},format='multipart')
  self.assertEqual(response.status_code,400)
 def test_cross_tenant_upload_denied(self):
  other=User.objects.create_user(username='other',password='Strong-password-123')
  org=Organization.objects.create(name='Other org',slug='other-org')
  Membership.objects.create(organization=org,user=other,role='owner')
  ds=Dataset.objects.create(organization=org,name='Private',created_by=other)
  response=self.client.post(f'/api/v1/datasets/{ds.pk}/uploads/',{'file':SimpleUploadedFile('a.txt',b'hello')},format='multipart')
  self.assertEqual(response.status_code,404)
 def test_upload_size_limit(self):
  from django.test import override_settings
  with override_settings(SDIX_MAX_UPLOAD_BYTES=4):
   file=SimpleUploadedFile('large.txt',b'12345')
   response=self.client.post(f'/api/v1/datasets/{self.dataset.pk}/uploads/',{'file':file},format='multipart')
  self.assertEqual(response.status_code,400)




class IntakeTenantSecurityTests(TestCase):
 def setUp(self):
  self.client = APIClient()
  self.user = User.objects.create_user(
   username='multi_org_user',
   password='Strong-test-password-123'
  )

  self.org_a = Organization.objects.create(
   name='Alpha Upload Org',
   slug='alpha-upload-org'
  )
  self.org_b = Organization.objects.create(
   name='Beta Upload Org',
   slug='beta-upload-org'
  )

  Membership.objects.create(
   organization=self.org_a,
   user=self.user,
   role='owner'
  )
  Membership.objects.create(
   organization=self.org_b,
   user=self.user,
   role='member'
  )

  self.dataset_b = Dataset.objects.create(
   organization=self.org_b,
   name='Beta private dataset',
   created_by=self.user
  )

  from apps.authn.services import create_api_key

  self.key, self.token = create_api_key(
   organization=self.org_a,
   user=self.user,
   name='Alpha upload key',
   scopes=['uploads.create']
  )

 def test_api_key_cannot_upload_to_another_organization(self):
  self.client.credentials(
   HTTP_AUTHORIZATION=f'Bearer {self.token}'
  )

  upload = SimpleUploadedFile(
   'foreign.txt',
   b'private organization data',
   content_type='text/plain'
  )

  response = self.client.post(
   f'/api/v1/datasets/{self.dataset_b.pk}/uploads/',
   {'file': upload},
   format='multipart'
  )

  self.assertEqual(response.status_code, 404)
  self.assertEqual(
   self.dataset_b.versions.count(),
   0
  )
  self.assertEqual(
   Artifact.objects.filter(
    dataset_version__dataset=self.dataset_b
   ).count(),
   0
  )
