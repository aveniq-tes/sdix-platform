from apps.authn.services import create_api_key
from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient
from apps.organizations.models import Membership, Organization
from apps.audit.models import AuditEvent
from .models import Dataset, DatasetVersion

User = get_user_model()

class TenantSecurityTests(TestCase):
 def setUp(self):
  self.client=APIClient()
  self.a=User.objects.create_user(username='alpha',password='Strong-test-password-123')
  self.b=User.objects.create_user(username='beta',password='Strong-test-password-123')
  self.org_a=Organization.objects.create(name='Alpha Org',slug='alpha-org')
  self.org_b=Organization.objects.create(name='Beta Org',slug='beta-org')
  Membership.objects.create(organization=self.org_a,user=self.a,role='owner')
  Membership.objects.create(organization=self.org_b,user=self.b,role='owner')
  self.ds_b=Dataset.objects.create(organization=self.org_b,name='Private data',created_by=self.b)
 def test_foreign_org_dataset_list_hidden(self):
  self.client.force_authenticate(self.a)
  r=self.client.get(f'/api/v1/organizations/{self.org_b.pk}/datasets/')
  self.assertEqual(r.status_code,404)
 def test_foreign_dataset_detail_hidden(self):
  self.client.force_authenticate(self.a)
  r=self.client.get(f'/api/v1/datasets/{self.ds_b.pk}/')
  self.assertEqual(r.status_code,404)
 def test_foreign_tenant_creation_denied(self):
  self.client.force_authenticate(self.a)
  r=self.client.post(f'/api/v1/organizations/{self.org_b.pk}/datasets/',{'name':'Should not exist'},format='json')
  self.assertEqual(r.status_code,404)

 def test_api_key_cannot_access_another_organization(self):
  # Alpha is also a member of Beta Org
  Membership.objects.create(
   organization=self.org_b,
   user=self.a,
   role='member'
  )

  # API key belongs specifically to Alpha Org
  key, token=create_api_key(
   organization=self.org_a,
   user=self.a,
   name='Alpha API Key',
   scopes=['datasets.read']
  )

  self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {token}')

  # Attempt to access Beta Org using Alpha's API key
  r=self.client.get(
   f'/api/v1/organizations/{self.org_b.pk}/datasets/'
  )

  self.assertEqual(r.status_code,404)

 def test_api_key_cannot_access_foreign_dataset_or_versions(self):

  Membership.objects.create(
   organization=self.org_b,
   user=self.a,
   role='member'
  )

  key, token=create_api_key(
   organization=self.org_a,
   user=self.a,
   name='Alpha API Key',
   scopes=['datasets.read']
  )

  self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {token}')

  detail=self.client.get(
   f'/api/v1/datasets/{self.ds_b.pk}/'
  )
  versions=self.client.get(
   f'/api/v1/datasets/{self.ds_b.pk}/versions/'
  )

  self.assertEqual(detail.status_code,404)
  self.assertEqual(versions.status_code,404)

 def test_auditor_cannot_create_dataset(self):
  audit=User.objects.create_user(username='audit',password='Strong-test-password-123')
  Membership.objects.create(organization=self.org_a,user=audit,role='auditor')
  self.client.force_authenticate(audit)
  r=self.client.post(f'/api/v1/organizations/{self.org_a.pk}/datasets/',{'name':'Denied'},format='json')
  self.assertEqual(r.status_code,403)

 def test_auditor_demotion_blocks_dataset_update(self):
  dataset=Dataset.objects.create(organization=self.org_a,name='Protected dataset',created_by=self.a)
  Membership.objects.filter(organization=self.org_a,user=self.a).update(role=Membership.Role.AUDITOR)
  self.client.force_authenticate(self.a)

  response=self.client.patch(
   f'/api/v1/datasets/{dataset.pk}/',
   {'name':'Unauthorized change'},
   format='json',
  )

  dataset.refresh_from_db()
  self.assertEqual(response.status_code,403)
  self.assertEqual(dataset.name,'Protected dataset')

 def test_removed_membership_hides_dataset_detail_from_session_user(self):
  dataset=Dataset.objects.create(organization=self.org_a,name='Membership dataset',created_by=self.a)
  Membership.objects.filter(organization=self.org_a,user=self.a).update(is_active=False)
  self.client.force_authenticate(self.a)

  response=self.client.get(f'/api/v1/datasets/{dataset.pk}/')

  self.assertEqual(response.status_code,404)

class RegistryAPITests(TestCase):
 def setUp(self):
  self.client=APIClient()
  self.user=User.objects.create_user(username='owner',password='Strong-test-password-123')
  self.client.force_authenticate(self.user)
 def test_org_creation_assigns_owner_membership(self):
  r=self.client.post('/api/v1/organizations/',{'name':'Research Team'},format='json')
  self.assertEqual(r.status_code,201)
  org=Organization.objects.get(pk=r.data['id'])
  membership=Membership.objects.get(organization=org,user=self.user)
  self.assertEqual(membership.role,'owner')
  self.assertEqual(r.data['current_user_role'],'owner')
  self.assertTrue(AuditEvent.objects.filter(organization=org,event_type='organization.created').exists())
 def test_member_can_create_dataset(self):
  org=Organization.objects.create(name='Lab',slug='lab')
  Membership.objects.create(organization=org,user=self.user,role='member')
  r=self.client.post(f'/api/v1/organizations/{org.pk}/datasets/',{'name':'Measurements','tags':['lab']},format='json')
  self.assertEqual(r.status_code,201)
  self.assertEqual(r.data['organization_id'],str(org.pk))
  self.assertTrue(AuditEvent.objects.filter(organization=org,event_type='dataset.created').exists())
 def test_versions_are_sequential_and_immutable(self):
  org=Organization.objects.create(name='Lab',slug='lab')
  Membership.objects.create(organization=org,user=self.user,role='owner')
  ds=Dataset.objects.create(organization=org,name='Dataset',created_by=self.user)
  endpoint=f'/api/v1/datasets/{ds.pk}/versions/'
  one=self.client.post(endpoint,{'label':'Original','record_count':5},format='json')
  two=self.client.post(endpoint,{'label':'Corrected','record_count':6},format='json')
  self.assertEqual(one.status_code,201)
  self.assertEqual(two.status_code,201)
  self.assertEqual(one.data['version_number'],1)
  self.assertEqual(two.data['version_number'],2)
  v=DatasetVersion.objects.get(pk=one.data['id'])
  v.label='Mutation attempt'
  with self.assertRaises(Exception): v.save()
 def test_invalid_checksum_rejected(self):
  org=Organization.objects.create(name='Lab',slug='lab')
  Membership.objects.create(organization=org,user=self.user,role='owner')
  ds=Dataset.objects.create(organization=org,name='Dataset',created_by=self.user)
  r=self.client.post(f'/api/v1/datasets/{ds.pk}/versions/',{'checksum_sha256':'bad'},format='json')
  self.assertEqual(r.status_code,400)
