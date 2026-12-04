from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from rest_framework.test import APIClient
from apps.organizations.models import Membership,Organization
from apps.datasets.models import Dataset,DatasetVersion
from apps.intake.models import Artifact
from apps.inspection.models import InspectionRun,Finding
from apps.evidence.models import Claim,ClaimAssessment,EvidenceItem,ClaimEvidenceLink
from apps.policy.models import AccessGrant,GrantEvent
from apps.policy.services import change_grant_lifecycle,create_grant
from .models import ReadinessAssessment
from .profiles import PROFILES
from .services import assess_dataset_readiness
User=get_user_model()
class EngineTests(TestCase):
 def setUp(self):
  self.user=User.objects.create_user(username="readiness",password="Strong-password-123")
  self.org=Organization.objects.create(name="Readiness",slug="readiness-test")
  Membership.objects.create(organization=self.org,user=self.user,role="owner")
  self.dataset=Dataset.objects.create(organization=self.org,name="Data",created_by=self.user)
  self.version=DatasetVersion.objects.create(dataset=self.dataset,version_number=1,created_by=self.user,checksum_sha256="a"*64)
 def allow_purpose(self,purpose):
  approver=User.objects.create_user(username=f"approver-{purpose}")
  Membership.objects.create(organization=self.org,user=approver,role="admin")
  evidence=EvidenceItem.objects.create(organization=self.org,dataset=self.dataset,kind="agreement_reference",title="Permission evidence",created_by=self.user)
  grant=create_grant(organization=self.org,actor=self.user,dataset=self.dataset,subject_user=self.user,action=PROFILES[purpose]["action"],purpose=purpose,basis="Test authorisation",evidence_item=evidence)
  change_grant_lifecycle(grant=grant,event_type="approved",actor=approver,reason="Reviewed test grant")
  return grant
 def artifact(self,state="clean",scan="clean"):
  content=b"a,b\n1,2\n"
  digest=__import__("hashlib").sha256(content).hexdigest()
  artifact=Artifact.objects.create(
   dataset_version=self.version,file=SimpleUploadedFile("test.csv",content,content_type="text/csv"),original_filename="test.csv",
   detected_format="csv",checksum_sha256=digest,byte_size=len(content),
   state=Artifact.State.QUARANTINED,scan_details={"result":scan}
  )
  if state == Artifact.State.CLEAN:
   artifact.state=Artifact.State.SCANNING
   artifact.save(update_fields=["state","updated_at"])
   artifact.scanner_name="test-scanner"
   artifact.scanner_version="1.0"
   artifact.scan_details={"result":"clean"}
   artifact.state=Artifact.State.CLEAN
   artifact.save(update_fields=["state","scanner_name","scanner_version","scan_details","updated_at"])
  elif state != Artifact.State.QUARANTINED:
   artifact.state=state
   artifact.save(update_fields=["state","updated_at"])
  return artifact
 def completed_run(self,artifact):
  r=InspectionRun.objects.create(
   organization=self.org,dataset_version=self.version,artifact=artifact,requested_by=self.user,
   artifact_storage_key=artifact.file.name,
   artifact_checksum_sha256=artifact.checksum_sha256,
   artifact_byte_size=artifact.byte_size,
   verified_sha256=artifact.checksum_sha256,
   verified_byte_size=artifact.byte_size,
  )
  r.state="running";r.save(update_fields=["state"])
  r.state="completed";r.save(update_fields=["state"])
  return r
 def assess(self,purpose=AccessGrant.Purpose.QUALITY):
  return assess_dataset_readiness(version=self.version,subject=self.user,purpose=purpose)
 def test_quality_profile_mapping(self):
  self.assertEqual(PROFILES[AccessGrant.Purpose.TRAINING]["action"],AccessGrant.Action.TRAIN)
  self.assertIn("rights",PROFILES[AccessGrant.Purpose.TRAINING]["required_claims"])
 def test_missing_artifact_is_insufficient(self):
  self.allow_purpose(AccessGrant.Purpose.QUALITY)
  self.assertEqual(self.assess()["outcome"],ReadinessAssessment.Outcome.INSUFFICIENT)
 def test_quarantined_artifact_blocks(self):
  self.allow_purpose(AccessGrant.Purpose.QUALITY)
  self.artifact("quarantined","pending")
  self.assertEqual(self.assess()["outcome"],ReadinessAssessment.Outcome.BLOCKED)
 def test_clean_artifact_without_inspection_insufficient(self):
  self.allow_purpose(AccessGrant.Purpose.QUALITY)
  self.artifact()
  result=self.assess()
  self.assertEqual(result["outcome"],ReadinessAssessment.Outcome.INSUFFICIENT)
  self.assertIn("inspection_run_for_current_artifact",result["snapshot"]["missing_evidence"])
 def test_clean_quality_profile_is_eligible(self):
  self.allow_purpose(AccessGrant.Purpose.QUALITY)
  a=self.artifact();self.completed_run(a)
  self.assertEqual(self.assess()["outcome"],ReadinessAssessment.Outcome.ELIGIBLE)
 def test_mismatched_verified_artifact_is_blocked(self):
  self.allow_purpose(AccessGrant.Purpose.QUALITY)
  a=self.artifact();r=self.completed_run(a)
  InspectionRun.objects.filter(pk=r.pk).update(verified_sha256="f"*64)
  result=self.assess()
  self.assertEqual(result["outcome"],ReadinessAssessment.Outcome.BLOCKED)
  self.assertIn("inspection_artifact_or_version_binding_changed",result["snapshot"]["blockers"])
 def test_replaced_private_object_is_blocked(self):
  self.allow_purpose(AccessGrant.Purpose.QUALITY)
  a=self.artifact();self.completed_run(a)
  with open(a.file.path,"wb") as sink:
   sink.write(b"z,b\n1,2\n")
  result=self.assess()
  self.assertEqual(result["outcome"],ReadinessAssessment.Outcome.BLOCKED)
  self.assertIn("artifact_checksum_mismatch",result["snapshot"]["blockers"])
 def test_truncated_private_object_is_blocked(self):
  self.allow_purpose(AccessGrant.Purpose.QUALITY)
  a=self.artifact();self.completed_run(a)
  with open(a.file.path,"wb") as sink:
   sink.write(b"")
  result=self.assess()
  self.assertEqual(result["outcome"],ReadinessAssessment.Outcome.BLOCKED)
  self.assertIn("artifact_size_mismatch",result["snapshot"]["blockers"])
 def test_critical_finding_blocks(self):
  self.allow_purpose(AccessGrant.Purpose.QUALITY)
  a=self.artifact();r=self.completed_run(a)
  Finding.objects.create(run=r,code="critical",category="security",severity="critical",title="Critical",description="Test finding")
  self.assertEqual(self.assess()["outcome"],ReadinessAssessment.Outcome.BLOCKED)
 def test_high_finding_requires_review(self):
  self.allow_purpose(AccessGrant.Purpose.QUALITY)
  a=self.artifact();r=self.completed_run(a)
  Finding.objects.create(run=r,code="high",category="quality",severity="high",title="High",description="Test finding")
  self.assertEqual(self.assess()["outcome"],ReadinessAssessment.Outcome.REVIEW)
 def test_denied_training_use_is_blocked_and_claims_missing(self):
  result=self.assess(AccessGrant.Purpose.TRAINING)
  self.assertEqual(result["outcome"],ReadinessAssessment.Outcome.BLOCKED)
  self.assertIn("policy_denied_for_intended_use",result["snapshot"]["blockers"])
  self.assertIn("rights",result["snapshot"]["missing_evidence"])
 def test_contradicting_claim_evidence_requires_review(self):
  self.allow_purpose(AccessGrant.Purpose.RESEARCH)
  claim=Claim.objects.create(organization=self.org,dataset=self.dataset,category="origin",statement="Source",created_by=self.user)
  ev=EvidenceItem.objects.create(organization=self.org,dataset=self.dataset,kind="declaration",title="Declaration",created_by=self.user)
  ClaimEvidenceLink.objects.create(claim=claim,evidence=ev,relation="contradicts",created_by=self.user)
  ClaimAssessment.objects.create(claim=claim,status="corroborated",method="external_validation",rationale="Review",reviewer=self.user)
  result=self.assess(AccessGrant.Purpose.RESEARCH)
  self.assertIn("origin_contradictory_evidence",result["snapshot"]["human_review_reasons"])
 def test_claim_assessment_without_support_does_not_pass(self):
  claim=Claim.objects.create(organization=self.org,dataset=self.dataset,category="origin",statement="Source",created_by=self.user)
  reviewer=User.objects.create_user(username="reviewer")
  Membership.objects.create(organization=self.org,user=reviewer,role="admin")
  ClaimAssessment.objects.create(claim=claim,status="corroborated",method="external_validation",rationale="Reviewed",reviewer=reviewer)
  result=self.assess(AccessGrant.Purpose.RESEARCH)
  self.assertIn("origin_supporting_evidence",result["snapshot"]["missing_evidence"])
class APIAndSnapshotTests(TestCase):
 def setUp(self):
  self.user=User.objects.create_user(username="readiness-api",password="Strong-password-123")
  self.org=Organization.objects.create(name="API tenant",slug="readiness-api")
  Membership.objects.create(organization=self.org,user=self.user,role="owner")
  self.ds=Dataset.objects.create(organization=self.org,name="Dataset",created_by=self.user)
  self.version=DatasetVersion.objects.create(dataset=self.ds,version_number=1,created_by=self.user)
  self.client=APIClient();self.client.force_authenticate(self.user)
  approver=User.objects.create_user(username="api-approver")
  Membership.objects.create(organization=self.org,user=approver,role="admin")
  evidence=EvidenceItem.objects.create(organization=self.org,dataset=self.ds,kind="agreement_reference",title="Permission",created_by=self.user)
  grant=create_grant(organization=self.org,actor=self.user,dataset=self.ds,subject_user=self.user,action=AccessGrant.Action.DATA_READ,purpose=AccessGrant.Purpose.QUALITY,basis="Test grant",evidence_item=evidence)
  change_grant_lifecycle(grant=grant,event_type=GrantEvent.EventType.APPROVED,actor=approver,reason="Approval")
  self.url=f"/api/v1/datasets/{self.ds.pk}/versions/{self.version.pk}/readiness-assessments/"
 def test_create_and_get_snapshot(self):
  r=self.client.post(self.url,{"purpose":"internal_quality_review","declared_context":{"description":"qa"}},format="json")
  self.assertEqual(r.status_code,201)
  self.assertEqual(r.data["outcome"],"insufficient_evidence")
  self.assertEqual(len(r.data["checksum_sha256"]),64)
  detail=self.client.get(f"/api/v1/readiness-assessments/{r.data['id']}/")
  self.assertEqual(detail.status_code,200)
 def test_snapshot_immutable(self):
  r=self.client.post(self.url,{"purpose":"internal_quality_review"},format="json")
  obj=ReadinessAssessment.objects.get(pk=r.data["id"]);obj.outcome="eligible"
  with self.assertRaises(Exception):obj.save()
 def test_foreign_tenant_cannot_retrieve(self):
  r=self.client.post(self.url,{"purpose":"internal_quality_review"},format="json")
  stranger=User.objects.create_user(username="stranger")
  foreign=Organization.objects.create(name="Foreign",slug="foreign-ready")
  Membership.objects.create(organization=foreign,user=stranger,role="owner")
  self.client.force_authenticate(stranger)
  self.assertEqual(self.client.get(f"/api/v1/readiness-assessments/{r.data['id']}/").status_code,404)
 def test_auditor_cannot_create(self):
  auditor=User.objects.create_user(username="auditor")
  Membership.objects.create(organization=self.org,user=auditor,role="auditor")
  self.client.force_authenticate(auditor)
  self.assertEqual(self.client.post(self.url,{"purpose":"internal_quality_review"},format="json").status_code,403)
 def test_invalid_profile_rejected(self):
  self.assertEqual(self.client.post(self.url,{"purpose":"bogus"},format="json").status_code,400)
 def test_context_must_be_object(self):
  self.assertEqual(self.client.post(self.url,{"purpose":"internal_quality_review","declared_context":[]},format="json").status_code,400)


class ReadinessTenantSecurityTests(TestCase):
    def setUp(self):
        from apps.authn.services import create_api_key
        from apps.readiness.services import create_assessment_record

        self.user = User.objects.create_user(
            username="readiness-multi-org",
            password="Strong-password-123",
        )

        self.org_a = Organization.objects.create(
            name="Readiness Alpha",
            slug="readiness-alpha",
        )
        self.org_b = Organization.objects.create(
            name="Readiness Beta",
            slug="readiness-beta",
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
            name="Beta private dataset",
            created_by=self.user,
        )
        self.version_b = DatasetVersion.objects.create(
            dataset=self.dataset_b,
            version_number=1,
            created_by=self.user,
            checksum_sha256="c" * 64,
        )

        self.assessment_b = create_assessment_record(
            version=self.version_b,
            actor=self.user,
            subject=self.user,
            purpose="internal_quality_review",
        )

        _, token = create_api_key(
            organization=self.org_a,
            user=self.user,
            name="Readiness Alpha API Key",
            scopes=["readiness.read", "readiness.create"],
        )

        self.client = APIClient()
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {token}"
        )

        self.version_url = (
            f"/api/v1/datasets/{self.dataset_b.pk}/"
            f"versions/{self.version_b.pk}/readiness-assessments/"
        )

    def test_api_key_cannot_list_foreign_readiness_assessments(self):
        response = self.client.get(self.version_url)

        self.assertEqual(response.status_code, 404)

    def test_api_key_cannot_create_foreign_readiness_assessment(self):
        before = ReadinessAssessment.objects.count()

        response = self.client.post(
            self.version_url,
            {"purpose": "internal_quality_review"},
            format="json",
        )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(ReadinessAssessment.objects.count(), before)

    def test_api_key_cannot_retrieve_foreign_readiness_assessment(self):
        response = self.client.get(
            f"/api/v1/readiness-assessments/{self.assessment_b.pk}/"
        )

        self.assertEqual(response.status_code, 404)
