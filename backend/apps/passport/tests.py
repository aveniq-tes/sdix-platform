import hashlib,json
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from rest_framework.test import APIClient
from apps.organizations.models import Membership,Organization
from apps.datasets.models import Dataset,DatasetVersion
from .models import PassportSnapshot

User=get_user_model()
class PassportTests(TestCase):
 def setUp(self):
  self.user=User.objects.create_user(username='passport-owner',password='Strong-password-123')
  self.org=Organization.objects.create(name='Passport org',slug='passport-org')
  Membership.objects.create(organization=self.org,user=self.user,role='owner')
  self.dataset=Dataset.objects.create(organization=self.org,name='Passport dataset',description='Test',created_by=self.user)
  self.version=DatasetVersion.objects.create(dataset=self.dataset,version_number=1,label='v1',created_by=self.user,checksum_sha256='a'*64,byte_size=1024)
  self.client=APIClient();self.client.force_authenticate(self.user)
 def create_snapshot(self):
  return self.client.post(f'/api/v1/datasets/{self.dataset.pk}/versions/{self.version.pk}/passports/',{},format='json')
 def test_snapshot_contains_limitations_and_checksum(self):
  response=self.create_snapshot()
  self.assertEqual(response.status_code,201)
  content=response.data['content']
  self.assertEqual(content['dataset']['name'],'Passport dataset')
  self.assertIn('limitations',content)
  self.assertIn('readiness_assessments',content)
  self.assertIn('lineage',content)
  self.assertIn('mapped_external_datasets',content['lineage'])
  canonical=json.dumps(content,sort_keys=True,separators=(',',':'),ensure_ascii=False,default=str)
  self.assertEqual(response.data['checksum_sha256'],hashlib.sha256(canonical.encode()).hexdigest())
 def test_snapshots_are_versioned_and_immutable(self):
  first=self.create_snapshot();second=self.create_snapshot()
  self.assertEqual(first.status_code,201);self.assertEqual(second.status_code,201)
  self.assertEqual(second.data['revision'],2)
  snapshot=PassportSnapshot.objects.get(pk=first.data['id'])
  snapshot.content={'changed':True}
  with self.assertRaises(ValidationError): snapshot.save()
 def test_other_tenant_cannot_read_snapshot(self):
  response=self.create_snapshot()
  other=User.objects.create_user(username='passport-other',password='Strong-password-123')
  org=Organization.objects.create(name='Other',slug='passport-other-org')
  Membership.objects.create(organization=org,user=other,role='owner')
  self.client.force_authenticate(other)
  result=self.client.get(f'/api/v1/passports/{response.data["id"]}/')
  self.assertEqual(result.status_code,404)


class PassportTenantSecurityTests(TestCase):
    def setUp(self):
        from apps.authn.services import create_api_key
        from apps.passport.services import create_passport_snapshot

        self.user = User.objects.create_user(
            username='passport-multi-org',
            password='Strong-password-123',
        )

        self.org_a = Organization.objects.create(
            name='Passport Alpha',
            slug='passport-alpha',
        )
        self.org_b = Organization.objects.create(
            name='Passport Beta',
            slug='passport-beta',
        )

        Membership.objects.create(
            organization=self.org_a,
            user=self.user,
            role=Membership.Role.OWNER,
        )
        Membership.objects.create(
            organization=self.org_b,
            user=self.user,
            role=Membership.Role.OWNER,
        )

        self.dataset_b = Dataset.objects.create(
            organization=self.org_b,
            name='Beta private dataset',
            created_by=self.user,
        )
        self.version_b = DatasetVersion.objects.create(
            dataset=self.dataset_b,
            version_number=1,
            label='v1',
            created_by=self.user,
            checksum_sha256='b' * 64,
            byte_size=2048,
        )

        self.snapshot_b = create_passport_snapshot(
            version=self.version_b,
            actor=self.user,
        )

        self.key, self.token = create_api_key(
            organization=self.org_a,
            user=self.user,
            name='Passport Alpha API Key',
            scopes=['passports.read', 'passports.create'],
        )

        self.client = APIClient()
        self.client.credentials(
            HTTP_AUTHORIZATION=f'Bearer {self.token}'
        )

    def test_api_key_cannot_list_foreign_dataset_passports(self):
        response = self.client.get(
            f'/api/v1/datasets/{self.dataset_b.pk}/versions/'
            f'{self.version_b.pk}/passports/'
        )

        self.assertEqual(response.status_code, 404)

    def test_api_key_cannot_create_foreign_dataset_passport(self):
        response = self.client.post(
            f'/api/v1/datasets/{self.dataset_b.pk}/versions/'
            f'{self.version_b.pk}/passports/',
            {},
            format='json',
        )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            PassportSnapshot.objects.filter(
                dataset_version=self.version_b
            ).count(),
            1,
        )

    def test_api_key_cannot_read_foreign_passport_snapshot(self):
        response = self.client.get(
            f'/api/v1/passports/{self.snapshot_b.pk}/'
        )

        self.assertEqual(response.status_code, 404)
