import hashlib
import os
import stat

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from rest_framework.test import APIClient

from apps.datasets.models import Dataset
from apps.organizations.models import Membership, Organization

from .models import Artifact

User = get_user_model()


class IntakeTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(
            username="uploader", password="Strong-password-123"
        )
        self.org = Organization.objects.create(
            name="Upload lab", slug="upload-lab"
        )
        Membership.objects.create(
            organization=self.org, user=self.user, role="owner"
        )
        self.dataset = Dataset.objects.create(
            organization=self.org, name="Demo dataset", created_by=self.user
        )
        self.client.force_authenticate(self.user)

    def upload(self, name, raw):
        response = self.client.post(
            f"/api/v1/datasets/{self.dataset.pk}/uploads/",
            {"file": SimpleUploadedFile(name, raw)},
            format="multipart",
        )
        return response

    def cleanup_artifact(self, artifact):
        if artifact.file and artifact.file.name:
            artifact.file.storage.delete(artifact.file.name)

    def test_csv_upload_uses_tenant_scoped_private_key_and_hashes(self):
        raw = b"name,value\nalpha,1\nbeta,2\n"
        response = self.upload("sample.csv", raw)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["state"], "quarantined")
        self.assertEqual(response.data["sha256"], hashlib.sha256(raw).hexdigest())

        artifact = Artifact.objects.get(pk=response.data["artifact_id"])
        self.addCleanup(self.cleanup_artifact, artifact)
        expected_prefix = (
            f"organizations/{self.org.pk}/datasets/{self.dataset.pk}/"
            f"versions/{artifact.dataset_version_id}/"
        )
        self.assertTrue(artifact.file.name.startswith(expected_prefix))
        self.assertTrue(artifact.file.name.endswith(f"{artifact.pk.hex}.csv"))
        self.assertNotIn("sample.csv", artifact.file.name)
        self.assertEqual(stat.S_IMODE(os.stat(artifact.file.path).st_mode), 0o600)
        with self.assertRaises(ValueError):
            artifact.file.storage.url(artifact.file.name)

        version = artifact.dataset_version
        self.assertEqual(version.checksum_sha256, response.data["sha256"])
        self.assertEqual(version.byte_size, len(raw))

    def test_scan_worker_marks_clean_result(self):
        raw = b"a,b\n1,2\n"
        response = self.upload("clean.csv", raw)
        artifact = Artifact.objects.get(pk=response.data["artifact_id"])
        self.addCleanup(self.cleanup_artifact, artifact)

        from .management.commands.scan_quarantine import process_artifact

        class FakeScanner:
            def scan_stream(self, source, max_bytes):
                return {
                    "result": "clean",
                    "response": "stream: OK",
                    "bytes_scanned": len(raw),
                }

            def version(self):
                return "ClamAV test build"

        state = process_artifact(artifact.pk, FakeScanner())
        artifact.refresh_from_db()
        self.assertEqual(state, Artifact.State.CLEAN)
        self.assertEqual(artifact.state, Artifact.State.CLEAN)

    def test_scan_worker_rejects_infected_result(self):
        response = self.upload("infected.txt", b"infected content")
        artifact = Artifact.objects.get(pk=response.data["artifact_id"])
        self.addCleanup(self.cleanup_artifact, artifact)

        from .management.commands.scan_quarantine import process_artifact

        class FakeScanner:
            def scan_stream(self, source, max_bytes):
                return {
                    "result": "infected",
                    "response": "stream: test FOUND",
                    "bytes_scanned": 15,
                }

            def version(self):
                return "ClamAV test build"

        state = process_artifact(artifact.pk, FakeScanner())
        artifact.refresh_from_db()
        self.assertEqual(state, Artifact.State.REJECTED)
        self.assertEqual(artifact.state, Artifact.State.REJECTED)

    def test_json_upload_is_accepted_into_quarantine(self):
        response = self.upload("records.json", b'{"records":[{"x":1}]}')
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["format"], "json")
        artifact = Artifact.objects.get(pk=response.data["artifact_id"])
        self.addCleanup(self.cleanup_artifact, artifact)

    def test_rejects_invalid_utf8_text(self):
        response = self.upload("invalid.txt", b"hello\xff")
        self.assertEqual(response.status_code, 400)

    def test_rejects_unapproved_extension(self):
        response = self.upload("script.py", b"print(1)")
        self.assertEqual(response.status_code, 400)

    def test_cross_tenant_upload_denied(self):
        other = User.objects.create_user(
            username="other", password="Strong-password-123"
        )
        org = Organization.objects.create(name="Other org", slug="other-org")
        Membership.objects.create(
            organization=org, user=other, role="owner"
        )
        dataset = Dataset.objects.create(
            organization=org, name="Private", created_by=other
        )
        response = self.client.post(
            f"/api/v1/datasets/{dataset.pk}/uploads/",
            {"file": SimpleUploadedFile("a.txt", b"hello")},
            format="multipart",
        )
        self.assertEqual(response.status_code, 404)

    def test_upload_size_limit(self):
        from django.test import override_settings

        with override_settings(SDIX_MAX_UPLOAD_BYTES=4):
            response = self.upload("large.txt", b"12345")
        self.assertEqual(response.status_code, 400)


class IntakeTenantSecurityTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(
            username="multi_org_user",
            password="Strong-test-password-123",
        )
        self.org_a = Organization.objects.create(
            name="Alpha Upload Org", slug="alpha-upload-org"
        )
        self.org_b = Organization.objects.create(
            name="Beta Upload Org", slug="beta-upload-org"
        )
        Membership.objects.create(
            organization=self.org_a, user=self.user, role="owner"
        )
        Membership.objects.create(
            organization=self.org_b, user=self.user, role="member"
        )
        self.dataset_b = Dataset.objects.create(
            organization=self.org_b,
            name="Beta private dataset",
            created_by=self.user,
        )
        from apps.authn.services import create_api_key

        self.key, self.token = create_api_key(
            organization=self.org_a,
            user=self.user,
            name="Alpha upload key",
            scopes=["uploads.create"],
        )

    def test_api_key_cannot_upload_to_another_organization(self):
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.token}")
        response = self.client.post(
            f"/api/v1/datasets/{self.dataset_b.pk}/uploads/",
            {
                "file": SimpleUploadedFile(
                    "foreign.txt", b"private organization data"
                )
            },
            format="multipart",
        )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.dataset_b.versions.count(), 0)
        self.assertEqual(
            Artifact.objects.filter(dataset_version__dataset=self.dataset_b).count(),
            0,
        )
