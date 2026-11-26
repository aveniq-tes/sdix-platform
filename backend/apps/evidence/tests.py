from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from rest_framework.test import APIClient
from apps.organizations.models import Membership,Organization
from apps.datasets.models import Dataset
from .models import Claim,ClaimAssessment,EvidenceItem

User=get_user_model()
class EvidenceAPITests(TestCase):
 def setUp(self):
  self.client=APIClient()
  self.owner=User.objects.create_user(username='evidence-owner',password='Strong-password-123')
  self.member=User.objects.create_user(username='evidence-member',password='Strong-password-123')
  self.org=Organization.objects.create(name='Evidence org',slug='evidence-org')
  Membership.objects.create(organization=self.org,user=self.owner,role='owner')
  Membership.objects.create(organization=self.org,user=self.member,role='member')
  self.dataset=Dataset.objects.create(organization=self.org,name='Sample dataset',created_by=self.owner)
  self.client.force_authenticate(self.owner)
 def test_create_claim_and_evidence_relation(self):
  claim_response=self.client.post(f'/api/v1/organizations/{self.org.pk}/claims/',{'dataset':str(self.dataset.pk),'category':'origin','statement':'Collected by the submitting research team.'},format='json')
  self.assertEqual(claim_response.status_code,201)
  claim_id=claim_response.data['id']
  evidence_response=self.client.post(f'/api/v1/claims/{claim_id}/evidence/',{'kind':'declaration','title':'Contributor declaration','description':'The source was the team field study.','relation':'supports'},format='json')
  self.assertEqual(evidence_response.status_code,201)
  evidence=EvidenceItem.objects.get(pk=evidence_response.data['id'])
  self.assertEqual(evidence.organization_id,self.org.pk)
  list_response=self.client.get(f'/api/v1/claims/{claim_id}/evidence/')
  self.assertEqual(list_response.status_code,200)
  self.assertEqual(list_response.data['count'],1)
 def test_claim_scope_must_match_tenant(self):
  other=Organization.objects.create(name='Other',slug='other')
  user=User.objects.create_user(username='other-owner',password='Strong-password-123')
  Membership.objects.create(organization=other,user=user,role='owner')
  ds=Dataset.objects.create(organization=other,name='Foreign',created_by=user)
  response=self.client.post(f'/api/v1/organizations/{self.org.pk}/claims/',{'dataset':str(ds.pk),'category':'origin','statement':'Wrong scope'},format='json')
  self.assertEqual(response.status_code,400)
 def test_automated_assessment_cannot_verify(self):
  claim=Claim.objects.create(organization=self.org,dataset=self.dataset,category='quality',statement='No missing values.',created_by=self.owner)
  response=self.client.post(f'/api/v1/claims/{claim.pk}/assessments/',{'status':'verified','method':'automated_analysis','rationale':'Automated check'},format='json')
  self.assertEqual(response.status_code,400)
 def test_claim_declarant_cannot_self_verify(self):
  claim=Claim.objects.create(organization=self.org,dataset=self.dataset,category='origin',statement='Origin declaration.',created_by=self.owner)
  response=self.client.post(f'/api/v1/claims/{claim.pk}/assessments/',{'status':'verified','method':'human_review','rationale':'Review done'},format='json')
  self.assertEqual(response.status_code,400)
 def test_member_cannot_submit_assessment(self):
  claim=Claim.objects.create(organization=self.org,dataset=self.dataset,category='quality',statement='Quality assertion.',created_by=self.owner)
  self.client.force_authenticate(self.member)
  response=self.client.post(f'/api/v1/claims/{claim.pk}/assessments/',{'status':'disputed','method':'human_review','rationale':'Question this assertion'},format='json')
  self.assertEqual(response.status_code,403)
 def test_verified_assessment_requires_reviewer_and_is_immutable(self):
  claim=Claim.objects.create(organization=self.org,dataset=self.dataset,category='origin',statement='Origin assertion.',created_by=self.member)
  evidence=EvidenceItem.objects.create(organization=self.org,dataset=self.dataset,kind='declaration',title='Source declaration',created_by=self.member)
  from .models import ClaimEvidenceLink
  ClaimEvidenceLink.objects.create(claim=claim,evidence=evidence,relation='supports',created_by=self.member)
  response=self.client.post(f'/api/v1/claims/{claim.pk}/assessments/',{'status':'verified','method':'human_review','rationale':'Evidence independently checked','confidence':'0.950'},format='json')
  self.assertEqual(response.status_code,201)
  assessment=ClaimAssessment.objects.get(pk=response.data['id'])
  assessment.rationale='Edit attempt'
  with self.assertRaises(ValidationError): assessment.save()
  self.assertEqual(claim.current_status,'verified')
 def test_http_external_evidence_url_rejected(self):
  claim=Claim.objects.create(organization=self.org,dataset=self.dataset,category='rights',statement='Rights declaration.',created_by=self.owner)
  response=self.client.post(f'/api/v1/claims/{claim.pk}/evidence/',{'kind':'external_reference','title':'External page','source_uri':'http://example.com','relation':'context'},format='json')
  self.assertEqual(response.status_code,400)
