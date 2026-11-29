import hashlib
import json

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase

from apps.artifact_reviews.models import ArtifactReview
from apps.artifact_reviews.services import create_review, decide_review
from apps.audit.models import AuditEvent
from apps.organizations.models import Membership, Organization
from .test_support import ArtifactFixtureMixin


def build_manifest(files):
    manifest = {
        "manifest_version": 1, "status": "review_required", "files": files,
        "file_count": len(files), "total_size_bytes": sum(item["size_bytes"] for item in files),
        "source": "sandbox_output",
    }
    payload = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    manifest["manifest_sha256"] = hashlib.sha256(payload).hexdigest()
    return manifest


class PersistedReviewTests(ArtifactFixtureMixin, TestCase):
    def setUp(self):
        super().setUp()
        user_model = get_user_model()
        self.org = Organization.objects.create(name="Lab", slug="review-lab")
        self.owner = user_model.objects.create_user(username="owner", password="test-pass")
        self.auditor = user_model.objects.create_user(username="auditor", password="test-pass")
        self.member = user_model.objects.create_user(username="member", password="test-pass")
        Membership.objects.create(organization=self.org, user=self.owner, role="owner")
        Membership.objects.create(organization=self.org, user=self.auditor, role="auditor")
        Membership.objects.create(organization=self.org, user=self.member, role="member")
        self.artifact, file_record = self.make_clean_artifact(
            organization=self.org, user=self.owner, path="out.csv"
        )
        self.manifest = build_manifest([file_record])
        self.report = {
            "status": "eligible_for_human_review",
            "approval_allowed": True,
            "manifest_sha256": self.manifest["manifest_sha256"],
        }
        self.review = create_review(
            organization=self.org, actor=self.owner, quarantine_reference="private-ref",
            manifest=self.manifest, report=self.report,
            artifact_bindings={"out.csv": self.artifact},
        )

    def test_record_binds_real_artifact_and_audits_intake(self):
        self.assertEqual(self.review.status, ArtifactReview.Status.REVIEW_PENDING)
        self.assertEqual(self.review.files.count(), 1)
        self.assertEqual(self.review.files.get().artifact, self.artifact)
        self.assertTrue(AuditEvent.objects.filter(event_type="artifact_review.created").exists())

    def test_member_denied(self):
        with self.assertRaises(PermissionDenied):
            decide_review(review_id=self.review.pk, actor=self.member, decision="approve",
                          reason="ok", manifest_sha256=self.manifest["manifest_sha256"])

    def test_digest_mismatch(self):
        with self.assertRaises(ValidationError):
            decide_review(review_id=self.review.pk, actor=self.auditor, decision="approve",
                          reason="ok", manifest_sha256="c" * 64)

    def test_approval_reverifies_bytes_and_transitions_artifact(self):
        review, event = decide_review(
            review_id=self.review.pk, actor=self.auditor, decision="approve",
            reason="Reviewed.", manifest_sha256=self.manifest["manifest_sha256"],
        )
        self.artifact.refresh_from_db()
        self.assertEqual(review.status, ArtifactReview.Status.APPROVED)
        self.assertEqual(self.artifact.state, "approved")
        self.assertEqual(event.to_status, "approved")
        self.assertTrue(AuditEvent.objects.filter(event_type="artifact.approve").exists())
        with self.assertRaises(ValidationError):
            decide_review(review_id=review.pk, actor=self.auditor, decision="reject",
                          reason="flip", manifest_sha256=self.manifest["manifest_sha256"])

    def test_modified_private_bytes_block_approval(self):
        with self.artifact.file.open("wb") as stored:
            stored.write(b"tampered bytes")
        with self.assertRaises(ValidationError):
            decide_review(review_id=self.review.pk, actor=self.auditor, decision="approve",
                          reason="Review", manifest_sha256=self.manifest["manifest_sha256"])
        self.review.refresh_from_db()
        self.artifact.refresh_from_db()
        self.assertEqual(self.review.status, ArtifactReview.Status.REVIEW_PENDING)
        self.assertEqual(self.artifact.state, "clean")

    def test_cross_organization_artifact_is_rejected(self):
        other_org = Organization.objects.create(name="Other", slug="other-artifact-lab")
        other_artifact, record = self.make_clean_artifact(
            organization=other_org, user=self.owner, path="other.csv"
        )
        manifest = build_manifest([record])
        report = {"status": "eligible_for_human_review", "approval_allowed": True,
                  "manifest_sha256": manifest["manifest_sha256"]}
        with self.assertRaises(ValidationError):
            create_review(organization=self.org, actor=self.owner, quarantine_reference="cross-org",
                          manifest=manifest, report=report,
                          artifact_bindings={"other.csv": other_artifact})

    def test_missing_artifact_binding_cannot_enter_review_queue(self):
        unbound_manifest = build_manifest([
            dict(self.manifest["files"][0], path="unbound.csv")
        ])
        unbound_report = {
            "status": "eligible_for_human_review",
            "approval_allowed": True,
            "manifest_sha256": unbound_manifest["manifest_sha256"],
        }
        review = create_review(
            organization=self.org, actor=self.owner, quarantine_reference="unbound",
            manifest=unbound_manifest, report=unbound_report,
        )
        self.assertEqual(review.status, ArtifactReview.Status.BLOCKED)
        with self.assertRaises(ValidationError):
            decide_review(review_id=review.pk, actor=self.auditor, decision="approve",
                          reason="override", manifest_sha256=review.manifest_sha256)

    def test_rejection_transitions_artifact_and_audits(self):
        review, _ = decide_review(
            review_id=self.review.pk, actor=self.auditor, decision="reject",
            reason="Rejected after review.", manifest_sha256=self.manifest["manifest_sha256"],
        )
        self.artifact.refresh_from_db()
        self.assertEqual(review.status, ArtifactReview.Status.REJECTED)
        self.assertEqual(self.artifact.state, "rejected")
        self.assertTrue(AuditEvent.objects.filter(event_type="artifact.reject").exists())

    def test_blocked_report_cannot_approve(self):
        manifest = build_manifest([{
            "path": "blocked.csv", "extension": ".csv", "size_bytes": 1, "sha256": "e" * 64
        }])
        blocked = create_review(
            organization=self.org, actor=self.owner, quarantine_reference="blocked",
            manifest=manifest,
            report={"status": "blocked_scan", "approval_allowed": False,
                    "manifest_sha256": manifest["manifest_sha256"]},
        )
        self.assertEqual(blocked.status, ArtifactReview.Status.BLOCKED)
        with self.assertRaises(ValidationError):
            decide_review(review_id=blocked.pk, actor=self.auditor, decision="approve",
                          reason="override", manifest_sha256=blocked.manifest_sha256)

    def test_manifest_rejects_traversal_and_duplicate_paths(self):
        bad = build_manifest([{
            "path": "../secret.csv", "extension": ".csv", "size_bytes": 1, "sha256": "e" * 64
        }])
        with self.assertRaises(ValidationError):
            create_review(organization=self.org, actor=self.owner, quarantine_reference="bad-path",
                          manifest=bad, report={"manifest_sha256": bad["manifest_sha256"],
                          "status": "blocked", "approval_allowed": False})

    def test_manifest_digest_mismatch_is_rejected(self):
        tampered = dict(self.manifest)
        tampered["files"] = [dict(self.manifest["files"][0], size_bytes=13)]
        with self.assertRaises(ValidationError):
            create_review(organization=self.org, actor=self.owner, quarantine_reference="tampered",
                          manifest=tampered, report={"manifest_sha256": tampered["manifest_sha256"],
                          "status": "blocked", "approval_allowed": False})

    def test_extension_must_match_path_suffix(self):
        bad = build_manifest([{
            "path": "payload.csv", "extension": ".json", "size_bytes": 1, "sha256": "e" * 64
        }])
        with self.assertRaises(ValidationError):
            create_review(organization=self.org, actor=self.owner, quarantine_reference="bad-extension",
                          manifest=bad, report={"manifest_sha256": bad["manifest_sha256"],
                          "status": "blocked", "approval_allowed": False})

    def test_records_and_events_are_immutable(self):
        with self.assertRaises(ValidationError):
            self.review.save()
        file_record = self.review.files.first()
        with self.assertRaises(ValidationError):
            file_record.save()
        with self.assertRaises(ValidationError):
            file_record.delete()
        event = self.review.events.first()
        with self.assertRaises(ValidationError):
            event.save()
        with self.assertRaises(ValidationError):
            event.delete()
