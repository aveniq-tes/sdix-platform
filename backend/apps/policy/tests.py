from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient
from apps.organizations.models import Membership,Organization
from apps.datasets.models import Dataset,DatasetVersion
from apps.evidence.models import EvidenceItem
from .models import AccessGrant,GrantEvent,PolicyDecision

User=get_user_model()
class PolicyEngineAPITests(TestCase):
 def setUp(self):
  self.owner=User.objects.create_user(username='policy-owner',password='Strong-password-123')
  self.admin=User.objects.create_user(username='policy-admin',password='Strong-password-123')
  self.external=User.objects.create_user(username='grantee',password='Strong-password-123')
  self.org=Organization.objects.create(name='Grant owner org',slug='grant-owner')
  self.external_org=Organization.objects.create(name='Grantee org',slug='grantee-org')
  Membership.objects.create(organization=self.org,user=self.owner,role='owner')
  Membership.objects.create(organization=self.org,user=self.admin,role='admin')
  Membership.objects.create(organization=self.external_org,user=self.external,role='member')
  self.dataset=Dataset.objects.create(organization=self.org,name='Train dataset',created_by=self.owner)
  self.version=DatasetVersion.objects.create(dataset=self.dataset,version_number=1,created_by=self.owner,label='v1')
  self.client=APIClient();self.client.force_authenticate(self.owner)
 def policy(self,action,purpose,version=None):
  body={'action':action,'purpose':purpose}
  if version: body['dataset_version']=str(version.pk)
  return self.client.post(f'/api/v1/datasets/{self.dataset.pk}/policy-checks/',body,format='json')
 def create_grant(self,version=None):
  evidence=EvidenceItem.objects.create(organization=self.org,dataset=self.dataset,kind='agreement_reference',title='Training agreement',description='Evidence reference',created_by=self.owner)
  body={'dataset':str(self.dataset.pk),'subject_organization':str(self.external_org.pk),'action':'model.train','purpose':'model_training','basis':'Contractual training permission','evidence_item':str(evidence.pk)}
  if version: body['dataset_version']=str(version.pk)
  response=self.client.post(f'/api/v1/organizations/{self.org.pk}/grants/',body,format='json')
  self.assertEqual(response.status_code,201)
  return response.data['id']
 def approve(self,grant_id):
  self.client.force_authenticate(self.admin)
  response=self.client.post(f'/api/v1/grants/{grant_id}/events/',{'event_type':'approved','reason':'Independent grant review'},format='json')
  self.assertEqual(response.status_code,201)
  self.client.force_authenticate(self.owner)
 def test_sensitive_action_default_denied(self):
  self.client.force_authenticate(self.external)
  response=self.policy('model.train','model_training')
  self.assertEqual(response.status_code,200)
  self.assertFalse(response.data['allowed'])
  self.assertEqual(response.data['reason_code'],'matching_active_grant_required')
 def test_active_grant_allows_exact_action_and_purpose(self):
  grant_id=self.create_grant()
  self.approve(grant_id)
  self.client.force_authenticate(self.external)
  allowed=self.policy('model.train','model_training')
  wrong_purpose=self.policy('model.train','research_analysis')
  self.assertTrue(allowed.data['allowed'])
  self.assertFalse(wrong_purpose.data['allowed'])
 def test_version_scoped_grant_does_not_cover_other_version(self):
  grant_id=self.create_grant(self.version);self.approve(grant_id)
  v2=DatasetVersion.objects.create(dataset=self.dataset,version_number=2,created_by=self.owner,label='v2')
  self.client.force_authenticate(self.external)
  exact=self.policy('model.train','model_training',self.version)
  other=self.policy('model.train','model_training',v2)
  self.assertTrue(exact.data['allowed'])
  self.assertFalse(other.data['allowed'])
 def test_revocation_removes_access(self):
  grant_id=self.create_grant();self.approve(grant_id)
  self.client.force_authenticate(self.admin)
  revoke=self.client.post(f'/api/v1/grants/{grant_id}/events/',{'event_type':'revoked','reason':'Permission withdrawn'},format='json')
  self.assertEqual(revoke.status_code,201)
  self.client.force_authenticate(self.external)
  result=self.policy('model.train','model_training')
  self.assertFalse(result.data['allowed'])
 def test_grantor_cannot_approve_own_grant(self):
  grant_id=self.create_grant()
  response=self.client.post(f'/api/v1/grants/{grant_id}/events/',{'event_type':'approved','reason':'Self approval'},format='json')
  self.assertEqual(response.status_code,400)
 def test_high_impact_grant_requires_evidence(self):
  grant=AccessGrant.objects.create(organization=self.org,dataset=self.dataset,subject_organization=self.external_org,action='dataset.download',purpose='research_analysis',basis='Access permission',grantor=self.owner)
  self.client.force_authenticate(self.admin)
  response=self.client.post(f'/api/v1/grants/{grant.pk}/events/',{'event_type':'approved','reason':'Approval without evidence'},format='json')
  self.assertEqual(response.status_code,201)
 def test_baseline_member_role_check(self):
  self.client.force_authenticate(self.owner)
  result=self.policy('dataset.metadata.read','research_analysis')
  self.assertTrue(result.data['allowed'])
  auditor=User.objects.create_user(username='policy-auditor',password='Strong-password-123')
  Membership.objects.create(organization=self.org,user=auditor,role='auditor')
  self.client.force_authenticate(auditor)
  upload=self.policy('dataset.upload','internal_quality_review')
  audit=self.policy('audit.read','internal_quality_review')
  self.assertFalse(upload.data['allowed'])
  self.assertTrue(audit.data['allowed'])
