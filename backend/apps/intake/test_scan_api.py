from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from rest_framework.test import APIClient

from apps.audit.models import AuditEvent
from apps.authn.services import create_api_key
from apps.datasets.models import Dataset
from apps.intake.models import Artifact, ArtifactScanOutboxEvent
from apps.organizations.models import Membership, Organization


User = get_user_model()


class ArtifactScanAPITests(TestCase):
    def setUp(self):
        self.organization = Organization.objects.create(
            name="Scan API Lab", slug="scan-api-lab"
        )
        self.other_organization = Organization.objects.create(
            name="Other Scan API Lab", slug="other-scan-api-lab"
        )
        self.owner = User.objects.create_user(
            username="scan-api-owner", password="Strong-password-123"
        )
        self.member = User.objects.create_user(
            username="scan-api-member", password="Strong-password-123"
        )
        self.other_owner = User.objects.create_user(
            username="scan-api-other-owner", password="Strong-password-123"
        )
        Membership.objects.create(
            organization=self.organization, user=self.owner, role=Membership.Role.OWNER
        )
        Membership.objects.create(
            organization=self.organization, user=self.member, role=Membership.Role.MEMBER
        )
        Membership.objects.create(
            organization=self.other_organization,
            user=self.other_owner,
            role=Membership.Role.OWNER,
        )
        self.dataset = Dataset.objects.create(
            organization=self.organization,
            name="Scan API dataset",
            created_by=self.owner,
        )
        client = APIClient()
        client.force_authenticate(self.owner)
        response = client.post(
            f"/api/v1/datasets/{self.dataset.pk}/uploads/",
            {"file": SimpleUploadedFile("scan.csv", b"name,value\nalpha,1\n")},
            format="multipart",
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.artifact = Artifact.objects.get(pk=response.data["artifact_id"])
        self.event = ArtifactScanOutboxEvent.objects.get(artifact=self.artifact)
        self.addCleanup(self.artifact.file.storage.delete, self.artifact.file.name)
        prefix = f"/api/v1/organizations/{self.organization.pk}/artifacts/{self.artifact.pk}"
        self.status_url = f"{prefix}/scan-status/"
        self.retry_url = f"{prefix}/scan-retry/"
        self.client = APIClient()

    def mark_failed(self):
        self.artifact.state = Artifact.State.FAILED
        self.artifact.scan_details = {"error_type": "ScannerUnavailable"}
        self.artifact.save(update_fields=["state", "scan_details", "updated_at"])
        self.event.status = ArtifactScanOutboxEvent.Status.PUBLISHED
        self.event.published_at = self.artifact.updated_at
        self.event.save(update_fields=["status", "published_at"])

    def test_active_member_can_read_safe_status_without_internal_scan_details(self):
        self.client.force_authenticate(self.member)
        response = self.client.get(self.status_url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["state"], Artifact.State.QUARANTINED)
        self.assertNotIn("scan_details", response.data)
        self.assertNotIn("storage", response.data)
        self.assertNotIn("file", response.data)
        self.assertNotIn("scanner_name", response.data)
        self.assertNotIn("scanner_version", response.data)

    def test_nonmember_cannot_read_scan_status(self):
        self.client.force_authenticate(self.other_owner)
        response = self.client.get(self.status_url)
        self.assertEqual(response.status_code, 404)

    def test_read_api_key_requires_artifacts_read_scope(self):
        _key, token = create_api_key(
            organization=self.organization,
            user=self.owner,
            name="scan status wrong scope",
            scopes=["uploads.create"],
        )
        response = APIClient().get(
            self.status_url, HTTP_AUTHORIZATION=f"Bearer {token}"
        )
        self.assertEqual(response.status_code, 403)

    def test_read_api_key_with_artifacts_read_scope_can_read_status(self):
        _key, token = create_api_key(
            organization=self.organization,
            user=self.owner,
            name="scan status key",
            scopes=["artifacts.read"],
        )
        response = APIClient().get(
            self.status_url, HTTP_AUTHORIZATION=f"Bearer {token}"
        )
        self.assertEqual(response.status_code, 200)

    def test_retry_requeues_failed_scan_and_writes_audit_event(self):
        self.mark_failed()
        self.client.force_authenticate(self.owner)
        response = self.client.post(self.retry_url, {}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["scan_status"], "retry_queued")
        self.assertFalse(response.data["already_queued"])
        self.artifact.refresh_from_db()
        self.event.refresh_from_db()
        self.assertEqual(self.artifact.state, Artifact.State.FAILED)
        self.assertEqual(self.event.status, ArtifactScanOutboxEvent.Status.PENDING)
        self.assertEqual(self.event.attempts, 0)
        self.assertIsNone(self.event.published_at)
        self.assertEqual(self.event.last_error, "")
        self.assertTrue(
            AuditEvent.objects.filter(
                organization=self.organization,
                actor=self.owner,
                event_type="artifact.scan.retry_requested",
                target_id=str(self.artifact.pk),
            ).exists()
        )

    def test_repeated_retry_is_idempotent_while_event_is_pending(self):
        self.mark_failed()
        self.client.force_authenticate(self.owner)
        first = self.client.post(self.retry_url, {}, format="json")
        second = self.client.post(self.retry_url, {}, format="json")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertTrue(second.data["already_queued"])
        self.assertEqual(
            AuditEvent.objects.filter(
                event_type="artifact.scan.retry_requested",
                target_id=str(self.artifact.pk),
            ).count(),
            1,
        )
        self.assertEqual(ArtifactScanOutboxEvent.objects.filter(artifact=self.artifact).count(), 1)

    def test_member_cannot_retry_failed_scan(self):
        self.mark_failed()
        self.client.force_authenticate(self.member)
        response = self.client.post(self.retry_url, {}, format="json")
        self.assertEqual(response.status_code, 403)

    def test_retry_api_key_requires_dedicated_scope(self):
        self.mark_failed()
        _key, token = create_api_key(
            organization=self.organization,
            user=self.owner,
            name="scan retry wrong scope",
            scopes=["artifacts.read"],
        )
        response = APIClient().post(
            self.retry_url,
            {},
            format="json",
            HTTP_AUTHORIZATION=f"Bearer {token}",
        )
        self.assertEqual(response.status_code, 403)

    def test_retry_api_key_with_dedicated_scope_can_retry(self):
        self.mark_failed()
        _key, token = create_api_key(
            organization=self.organization,
            user=self.owner,
            name="scan retry key",
            scopes=["artifacts.scan.retry"],
        )
        response = APIClient().post(
            self.retry_url,
            {},
            format="json",
            HTTP_AUTHORIZATION=f"Bearer {token}",
        )
        self.assertEqual(response.status_code, 200, response.data)

    def test_nonfailed_artifact_cannot_be_retried(self):
        self.client.force_authenticate(self.owner)
        response = self.client.post(self.retry_url, {}, format="json")
        self.assertEqual(response.status_code, 400)
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, ArtifactScanOutboxEvent.Status.PENDING)

    def test_retry_api_key_cannot_cross_organization_boundary(self):
        self.mark_failed()
        _key, token = create_api_key(
            organization=self.other_organization,
            user=self.other_owner,
            name="foreign scan retry key",
            scopes=["artifacts.scan.retry"],
        )
        response = APIClient().post(
            self.retry_url,
            {},
            format="json",
            HTTP_AUTHORIZATION=f"Bearer {token}",
        )
        self.assertEqual(response.status_code, 404)
