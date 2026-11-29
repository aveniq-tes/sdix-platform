from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from rest_framework.test import APIClient
from apps.organizations.models import Membership, Organization
from apps.projects.models import ResearchProject
from .models import ReproducibilitySnapshot

User = get_user_model()


class ReproducibilitySnapshotTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="snapshot-owner", password="Strong-test-password-123")
        self.org = Organization.objects.create(name="Snapshot Lab", slug="snapshot-lab")
        Membership.objects.create(organization=self.org, user=self.user, role=Membership.Role.OWNER)
        self.project = ResearchProject.objects.create(organization=self.org, title="Climate study", created_by=self.user)
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.url = f"/api/v1/projects/{self.project.pk}/snapshots/"

    def test_create_snapshot_returns_manifest_and_digest(self):
        response = self.client.post(self.url, {}, format="json")
        self.assertEqual(response.status_code, 201)
        row = ReproducibilitySnapshot.objects.get(pk=response.data["id"])
        self.assertEqual(row.manifest["schema_version"], "sdix.research-manifest.v1")
        self.assertEqual(row.manifest_sha256, ReproducibilitySnapshot.digest_manifest(row.manifest))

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
