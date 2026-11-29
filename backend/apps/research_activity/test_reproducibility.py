from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from rest_framework.test import APIClient

from apps.authn.services import create_api_key
from apps.datasets.models import Dataset, DatasetVersion
from apps.evidence.models import Claim, ClaimAssessment, ClaimEvidenceLink, EvidenceItem
from apps.organizations.models import Membership, Organization
from apps.projects.models import ProjectDataset, ResearchProject
from .models import ReproducibilitySnapshot

User = get_user_model()


class ReproducibilitySnapshotTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="snapshot-owner", password="Strong-test-password-123")
        self.org = Organization.objects.create(name="Snapshot Lab", slug="snapshot-lab")
        Membership.objects.create(organization=self.org, user=self.user, role=Membership.Role.OWNER)
        self.project = ResearchProject.objects.create(
            organization=self.org, title="Climate study",
            research_question="How does rainfall vary?", created_by=self.user,
        )
        self.dataset = Dataset.objects.create(
            organization=self.org, name="Rainfall observations", created_by=self.user,
        )
        self.version = DatasetVersion.objects.create(
            dataset=self.dataset, version_number=1, label="Original measurements",
            checksum_sha256="a" * 64, record_count=25, created_by=self.user,
        )
        ProjectDataset.objects.create(
            project=self.project, dataset_version=self.version, added_by=self.user,
            purpose="Primary observations",
        )
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.url = f"/api/v1/projects/{self.project.pk}/snapshots/"

    def test_create_snapshot_returns_manifest_and_digest(self):
        response = self.client.post(self.url, {}, format="json")
        self.assertEqual(response.status_code, 201)
        row = ReproducibilitySnapshot.objects.get(pk=response.data["id"])
        self.assertEqual(row.manifest["schema_version"], "sdix.research-manifest.v1")
        self.assertEqual(row.manifest_sha256, ReproducibilitySnapshot.digest_manifest(row.manifest))
        self.assertEqual(row.manifest["dataset_versions"][0]["version_id"], str(self.version.pk))
        self.assertEqual(row.manifest["dataset_versions"][0]["checksum_sha256"], "a" * 64)

    def test_snapshot_captures_dataset_level_claim_evidence_and_review_trail(self):
        evidence = EvidenceItem.objects.create(
            organization=self.org, dataset=self.dataset, kind=EvidenceItem.Kind.DECLARATION,
            title="Field collection declaration", description="Collected by the field team.",
            created_by=self.user,
        )
        claim = Claim.objects.create(
            organization=self.org, dataset=self.dataset, category=Claim.Category.ORIGIN,
            statement="The measurements were collected by the field team.", created_by=self.user,
        )
        ClaimEvidenceLink.objects.create(
            claim=claim, evidence=evidence, relation=ClaimEvidenceLink.Relation.SUPPORTS,
            note="Signed field declaration", created_by=self.user,
        )
        ClaimAssessment.objects.create(
            claim=claim, status=ClaimAssessment.Status.CORROBORATED,
            method=ClaimAssessment.Method.HUMAN, rationale="Declaration reviewed.",
            reviewer=self.user,
        )

        response = self.client.post(self.url, {}, format="json")
        self.assertEqual(response.status_code, 201)
        manifest = response.data["manifest"]
        self.assertEqual(len(manifest["evidence_items"]), 1)
        self.assertEqual(len(manifest["claims"]), 1)
        self.assertEqual(manifest["claims"][0]["evidence_links"][0]["relation"], "supports")
        self.assertEqual(manifest["claims"][0]["evidence_links"][0]["note"], "Signed field declaration")
        self.assertEqual(manifest["claims"][0]["assessments"][0]["status"], "corroborated")

    def test_snapshot_is_immutable(self):
        response = self.client.post(self.url, {}, format="json")
        row = ReproducibilitySnapshot.objects.get(pk=response.data["id"])
        row.sequence = 99
        with self.assertRaises(ValidationError):
            row.save()
        with self.assertRaises(ValidationError):
            row.delete()

    def test_non_member_cannot_access_snapshot(self):
        outsider = User.objects.create_user(username="snapshot-outsider", password="Strong-test-password-123")
        self.client.force_authenticate(outsider)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(self.client.post(self.url, {}, format="json").status_code, 404)

    def test_snapshot_detail_is_scoped_to_project(self):
        response = self.client.post(self.url, {}, format="json")
        snapshot_id = response.data["id"]
        other_project = ResearchProject.objects.create(
            organization=self.org, title="Separate project", created_by=self.user,
        )
        detail_url = f"/api/v1/projects/{other_project.pk}/snapshots/{snapshot_id}/"
        self.assertEqual(self.client.get(detail_url).status_code, 404)

    def test_auditor_can_read_but_cannot_create_snapshot(self):
        auditor = User.objects.create_user(username="snapshot-auditor", password="Strong-test-password-123")
        Membership.objects.create(organization=self.org, user=auditor, role=Membership.Role.AUDITOR)
        self.client.force_authenticate(auditor)
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.assertEqual(self.client.post(self.url, {}, format="json").status_code, 403)

    def test_api_key_must_have_project_scope(self):
        _, token = create_api_key(
            organization=self.org, user=self.user,
            name="snapshot read-only key", scopes=["projects.read"],
        )
        self.client.force_authenticate(None)
        read = self.client.get(self.url, HTTP_AUTHORIZATION=f"Bearer {token}")
        write = self.client.post(self.url, {}, format="json", HTTP_AUTHORIZATION=f"Bearer {token}")
        self.assertEqual(read.status_code, 200)
        self.assertEqual(write.status_code, 403)
