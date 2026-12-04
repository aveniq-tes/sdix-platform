from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient
from apps.organizations.models import Membership,Organization
from apps.datasets.models import Dataset,DatasetVersion
from apps.evidence.models import EvidenceItem
from .models import AccessGrant,GrantEvent,PolicyDecision,PolicyChangeSimulation
from .services import change_grant_lifecycle,create_grant
User=get_user_model()
class PolicyChangeSimulationTests(TestCase):
 def setUp(self):
  self.owner=User.objects.create_user(username="change-owner",password="Strong-password-123")
  self.approver=User.objects.create_user(username="change-approver",password="Strong-password-123")
  self.external=User.objects.create_user(username="change-subject",password="Strong-password-123")
  self.org=Organization.objects.create(name="Change policy org",slug="change-policy")
  self.external_org=Organization.objects.create(name="Grant recipients",slug="change-recipients")
  Membership.objects.create(organization=self.org,user=self.owner,role="owner")
  Membership.objects.create(organization=self.org,user=self.approver,role="admin")
  Membership.objects.create(organization=self.external_org,user=self.external,role="member")
  self.dataset=Dataset.objects.create(organization=self.org,name="Change simulation dataset",created_by=self.owner)
  self.version=DatasetVersion.objects.create(dataset=self.dataset,version_number=1,created_by=self.owner)
  self.client=APIClient();self.client.force_authenticate(self.owner)
  self.url=f"/api/v1/organizations/{self.org.pk}/policy-change-simulations/"
 def evidence(self):
  return EvidenceItem.objects.create(organization=self.org,dataset=self.dataset,kind="agreement_reference",title="Permission evidence",created_by=self.owner)
 def create_active_grant(self,version=None):
  grant=create_grant(organization=self.org,actor=self.owner,dataset=self.dataset,dataset_version=version,subject_organization=self.external_org,action="model.train",purpose="model_training",basis="Test licence",evidence_item=self.evidence())
  change_grant_lifecycle(grant=grant,event_type="approved",actor=self.approver,reason="Approved for test")
  return grant
 def post_revoke(self,grant,subject=None,version=None):
  body={"operation":"revoke","dataset":str(self.dataset.pk),"target_grant":str(grant.pk)}
  if subject:body["subject_user"]=str(subject.pk)
  if version:body["dataset_version"]=str(version.pk)
  return self.client.post(self.url,body,format="json")
 def test_revoke_preview_reports_access_removed_without_revoking(self):
  grant=self.create_active_grant()
  events_before=GrantEvent.objects.count();decisions_before=PolicyDecision.objects.count()
  r=self.post_revoke(grant)
  self.assertEqual(r.status_code,201)
  self.assertEqual(r.data["snapshot"]["summary"]["access_removed"],1)
  self.assertEqual(r.data["snapshot"]["matrix"][0]["before"]["allowed"],True)
  self.assertEqual(r.data["snapshot"]["matrix"][0]["proposed"]["allowed"],False)
  self.assertEqual(GrantEvent.objects.count(),events_before)
  self.assertEqual(PolicyDecision.objects.count(),decisions_before)
  self.assertEqual(grant.lifecycle_status,"active")
 def test_other_active_grant_prevents_access_loss(self):
  grant=self.create_active_grant()
  second=self.create_active_grant()
  r=self.post_revoke(grant)
  self.assertEqual(r.status_code,201)
  self.assertEqual(r.data["snapshot"]["summary"]["unchanged_allowed"],1)
  self.assertTrue(r.data["snapshot"]["matrix"][0]["proposed"]["allowed"])
 def test_specific_version_revoke_only_evaluates_scoped_version(self):
  grant=self.create_active_grant(self.version)
  v2=DatasetVersion.objects.create(dataset=self.dataset,version_number=2,created_by=self.owner)
  r=self.post_revoke(grant)
  self.assertEqual(r.status_code,201)
  self.assertEqual(r.data["snapshot"]["versions_evaluated"],1)
  self.assertEqual(r.data["snapshot"]["matrix"][0]["dataset_version_id"],str(self.version.pk))
 def test_hypothetical_grant_preview_reports_access_gain_without_creation(self):
  evidence=self.evidence()
  grants_before=AccessGrant.objects.count();events_before=GrantEvent.objects.count()
  body={"operation":"grant","dataset":str(self.dataset.pk),"subject_user":str(self.external.pk),"action":"model.train","purpose":"model_training","evidence_item":str(evidence.pk)}
  r=self.client.post(self.url,body,format="json")
  self.assertEqual(r.status_code,201)
  self.assertEqual(r.data["snapshot"]["summary"]["access_added"],1)
  self.assertFalse(r.data["snapshot"]["matrix"][0]["before"]["allowed"])
  self.assertTrue(r.data["snapshot"]["matrix"][0]["proposed"]["allowed"])
  self.assertEqual(AccessGrant.objects.count(),grants_before)
  self.assertEqual(GrantEvent.objects.count(),events_before)
  self.assertEqual(r.data["snapshot"]["proposed_grant"]["evidence_item_id"],str(evidence.pk))
 def test_simulation_snapshot_is_immutable(self):
  grant=self.create_active_grant()
  r=self.post_revoke(grant)
  obj=PolicyChangeSimulation.objects.get(pk=r.data["id"]);obj.snapshot={"tampered":True}
  with self.assertRaises(Exception):obj.save()
 def test_only_org_admin_can_simulate(self):
  member=User.objects.create_user(username="policy-member")
  Membership.objects.create(organization=self.org,user=member,role="member")
  self.client.force_authenticate(member)
  r=self.client.post(self.url,{"operation":"grant","dataset":str(self.dataset.pk),"subject_user":str(self.external.pk),"action":"model.train","purpose":"model_training","evidence_item":str(self.evidence().pk)},format="json")
  self.assertEqual(r.status_code,404)
 def test_cross_tenant_grant_rejected(self):
  foreign=Organization.objects.create(name="Foreign grants",slug="foreign-grants")
  Membership.objects.create(organization=foreign,user=self.owner,role="owner")
  foreign_dataset=Dataset.objects.create(organization=foreign,name="Foreign dataset",created_by=self.owner)
  grant=create_grant(organization=foreign,actor=self.owner,dataset=foreign_dataset,subject_user=self.external,action="model.train",purpose="model_training",basis="x")
  r=self.post_revoke(grant)
  self.assertEqual(r.status_code,400)
 def test_detail_endpoint_retrieves_simulation(self):
  grant=self.create_active_grant()
  r=self.post_revoke(grant)
  detail=self.client.get(f"/api/v1/policy-change-simulations/{r.data['id']}/")
  self.assertEqual(detail.status_code,200)
  self.assertEqual(detail.data["checksum_sha256"],r.data["checksum_sha256"])
