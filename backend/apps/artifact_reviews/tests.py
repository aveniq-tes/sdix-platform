from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase

from apps.artifact_reviews.models import ArtifactReview
from apps.artifact_reviews.services import create_review, decide_review
from apps.audit.models import AuditEvent
from apps.organizations.models import Membership, Organization


class PersistedReviewTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.org = Organization.objects.create(name="Lab", slug="review-lab")
        self.owner = user_model.objects.create_user(username="owner", password="test-pass")
        self.auditor = user_model.objects.create_user(username="auditor", password="test-pass")
        self.member = user_model.objects.create_user(username="member", password="test-pass")
        Membership.objects.create(organization=self.org, user=self.owner, role="owner")
        Membership.objects.create(organization=self.org, user=self.auditor, role="auditor")
        Membership.objects.create(organization=self.org, user=self.member, role="member")
        self.manifest = {
            "manifest_sha256": "a" * 64,
            "files": [{"path": "out.csv", "extension": ".csv", "size_bytes": 12, "sha256": "b" * 64}],
            "file_count": 1,
            "total_size_bytes": 12,
        }
        self.report = {
            "status": "eligible_for_human_review",
            "approval_allowed": True,
            "manifest_sha256": "a" * 64,
        }
        self.review = create_review(
            organization=self.org, actor=self.owner, quarantine_reference="private-ref",
            manifest=self.manifest, report=self.report,
        )

    def test_record_and_audit_on_intake(self):
        self.assertEqual(self.review.status, "review_pending")
        self.assertEqual(self.review.events.count(), 1)
        self.assertEqual(self.review.files.count(), 1)
        self.assertEqual(self.review.files.get().sha256, "b" * 64)
        self.assertTrue(AuditEvent.objects.filter(event_type="artifact_review.created").exists())

    def test_member_denied(self):
        with self.assertRaises(PermissionDenied):
            decide_review(
                review_id=self.review.pk, actor=self.member, decision="approve",
                reason="ok", manifest_sha256="a" * 64,
            )

    def test_digest_mismatch(self):
        with self.assertRaises(ValidationError):
            decide_review(
                review_id=self.review.pk, actor=self.auditor, decision="approve",
                reason="ok", manifest_sha256="c" * 64,
            )

    def test_decision_one_way_and_audited(self):
        review, event = decide_review(
            review_id=self.review.pk, actor=self.auditor, decision="approve",
            reason="Reviewed.", manifest_sha256="a" * 64,
        )
        self.assertEqual(review.status, "approved")
        self.assertEqual(event.to_status, "approved")
        self.assertEqual(review.events.count(), 2)
        self.assertTrue(AuditEvent.objects.filter(event_type="artifact_review.approve").exists())
        with self.assertRaises(ValidationError):
            decide_review(
                review_id=review.pk, actor=self.auditor, decision="reject",
                reason="flip", manifest_sha256="a" * 64,
            )

    def test_blocked_report_cannot_approve(self):
        blocked = create_review(
            organization=self.org, actor=self.owner, quarantine_reference="blocked",
            manifest={
                "manifest_sha256": "d" * 64,
                "files": [{"path": "blocked.csv", "extension": ".csv", "size_bytes": 1, "sha256": "e" * 64}],
                "file_count": 1, "total_size_bytes": 1,
            },
            report={"status": "blocked_scan", "approval_allowed": False, "manifest_sha256": "d" * 64},
        )
        with self.assertRaises(ValidationError):
            decide_review(
                review_id=blocked.pk, actor=self.auditor, decision="approve",
                reason="override", manifest_sha256="d" * 64,
            )

    def test_manifest_rejects_traversal_and_duplicate_paths(self):
        bad = {
            "manifest_sha256": "f" * 64,
            "files": [{"path": "../secret.csv", "extension": ".csv", "size_bytes": 1, "sha256": "e" * 64}],
        }
        with self.assertRaises(ValidationError):
            create_review(
                organization=self.org, actor=self.owner, quarantine_reference="bad-path",
                manifest=bad,
                report={"manifest_sha256": "f" * 64, "status": "blocked", "approval_allowed": False},
            )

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
