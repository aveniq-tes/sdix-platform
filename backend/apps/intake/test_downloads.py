import hashlib
import json
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.test import TestCase
from rest_framework.test import APIClient

from apps.artifact_reviews.services import create_review, decide_review
from apps.authn.services import create_api_key
from apps.audit.models import AuditEvent
from apps.organizations.models import Membership, Organization
from .models import Artifact
from .test_support import ArtifactFixtureMixin

User = get_user_model()


def manifest_for(record):
    manifest = {
        "manifest_version": 1,
        "status": "review_required",
        "files": [record],
        "file_count": 1,
        "total_size_bytes": record["size_bytes"],
        "source": "sandbox_output",
    }
    payload = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    manifest["manifest_sha256"] = hashlib.sha256(payload).hexdigest()
    return manifest


class ApprovedArtifactDownloadTests(ArtifactFixtureMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.organization = Organization.objects.create(
            name="Download Lab", slug="download-lab"
        )
        self.other_organization = Organization.objects.create(
            name="Other Download Lab", slug="other-download-lab"
        )
        self.owner = User.objects.create_user(
            username="download-owner", password="Strong-password-123"
        )
        self.member = User.objects.create_user(
            username="download-member", password="Strong-password-123"
        )
        self.other_owner = User.objects.create_user(
            username="download-other-owner", password="Strong-password-123"
        )
        Membership.objects.create(
            organization=self.organization, user=self.owner, role="owner"
        )
        Membership.objects.create(
            organization=self.organization, user=self.member, role="member"
        )
        Membership.objects.create(
            organization=self.other_organization,
            user=self.other_owner,
            role="owner",
        )

        self.raw = b"sample,value\nalpha,1\n"
        self.artifact, self.file_record = self.make_clean_artifact(
            organization=self.organization,
            user=self.owner,
            path="research.csv",
            content=self.raw,
        )
        self.manifest = manifest_for(self.file_record)
        self.review = create_review(
            organization=self.organization,
            actor=self.owner,
            quarantine_reference="private-review-reference",
            manifest=self.manifest,
            report={
                "status": "eligible_for_human_review",
                "approval_allowed": True,
                "manifest_sha256": self.manifest["manifest_sha256"],
            },
            artifact_bindings={"research.csv": self.artifact},
        )
        self.client = APIClient()
        self.url = (
            f"/api/v1/organizations/{self.organization.pk}/"
            f"artifacts/{self.artifact.pk}/download/"
        )

    def approve(self):
        decide_review(
            review_id=self.review.pk,
            actor=self.owner,
            decision="approve",
            reason="Approved for controlled research access.",
            manifest_sha256=self.review.manifest_sha256,
        )

    def test_pending_artifact_cannot_be_downloaded(self):
        self.client.force_authenticate(self.member)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 404)

    def test_active_member_can_download_approved_bytes_and_audit_is_written(self):
        self.approve()
        self.client.force_authenticate(self.member)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(b"".join(response.streaming_content), self.raw)
        self.assertIn("attachment;", response["Content-Disposition"])
        self.assertNotIn("research.csv", response["Content-Disposition"])
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")
        self.assertIn("no-store", response["Cache-Control"])
        event = AuditEvent.objects.get(
            organization=self.organization,
            event_type="artifact.downloaded",
            target_id=str(self.artifact.pk),
        )
        self.assertEqual(event.actor, self.member)
        self.assertEqual(event.metadata["review_id"], str(self.review.pk))
        self.assertEqual(event.metadata["sha256"], hashlib.sha256(self.raw).hexdigest())

    def test_nonmember_cannot_download_another_organizations_artifact(self):
        self.approve()
        self.client.force_authenticate(self.other_owner)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 404)

    def test_api_key_requires_artifacts_read_scope(self):
        self.approve()
        _, token = create_api_key(
            organization=self.organization,
            user=self.owner,
            name="wrong download scope",
            scopes=["artifact_reviews.read"],
        )
        response = APIClient().get(
            self.url, HTTP_AUTHORIZATION=f"Bearer {token}"
        )
        self.assertEqual(response.status_code, 403)

    def test_api_key_with_artifacts_read_scope_can_download(self):
        self.approve()
        _, token = create_api_key(
            organization=self.organization,
            user=self.owner,
            name="artifact download key",
            scopes=["artifacts.read"],
        )
        response = APIClient().get(
            self.url, HTTP_AUTHORIZATION=f"Bearer {token}"
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(b"".join(response.streaming_content), self.raw)

    def test_tampered_bytes_are_not_downloaded_and_integrity_failure_is_audited(self):
        self.approve()
        stored_path = Path(self.artifact.file.storage.path(self.artifact.file.name))
        stored_path.write_bytes(b"tampered payload")
        self.client.force_authenticate(self.member)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 500)
        self.assertEqual(
            AuditEvent.objects.filter(
                organization=self.organization,
                event_type="artifact.download_blocked_integrity",
                target_id=str(self.artifact.pk),
            ).count(),
            1,
        )
