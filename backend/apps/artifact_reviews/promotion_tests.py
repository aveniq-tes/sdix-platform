import uuid

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase

from apps.artifact_reviews.models import (
    ArtifactPromotion,
    ArtifactPromotionEvent,
    ArtifactReview,
    ArtifactReviewFile,
)
from apps.artifact_reviews.promotion_services import request_promotion
from apps.audit.models import AuditEvent
from apps.datasets.models import Dataset, DatasetVersion
from apps.intake.models import Artifact
from apps.organizations.models import Membership, Organization
from apps.projects.models import ResearchProject


class ArtifactPromotionRequestTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.owner = User.objects.create_user(username="prom-owner", password="test-pass")
        self.member = User.objects.create_user(username="prom-member", password="test-pass")
        self.other_owner = User.objects.create_user(username="prom-other", password="test-pass")
        self.organization = Organization.objects.create(name="Promotion Lab", slug="promotion-lab")
        self.other_org = Organization.objects.create(name="Other Lab", slug="promotion-other")
        Membership.objects.create(organization=self.organization, user=self.owner, role=Membership.Role.OWNER)
        Membership.objects.create(organization=self.organization, user=self.member, role=Membership.Role.MEMBER)
        Membership.objects.create(organization=self.other_org, user=self.other_owner, role=Membership.Role.OWNER)

        self.dataset = Dataset.objects.create(
            organization=self.organization, name="Approved dataset", created_by=self.owner
        )
        self.version = DatasetVersion.objects.create(
            dataset=self.dataset, version_number=1, checksum_sha256="a" * 64,
            byte_size=8, created_by=self.owner,
        )
        self.artifact = Artifact.objects.create(
            dataset_version=self.version, original_filename="data.csv",
            detected_format="csv", checksum_sha256="a" * 64, byte_size=8,
        )
        self.artifact.state = Artifact.State.SCANNING
        self.artifact.save(update_fields=["state", "updated_at"])
        self.artifact.scanner_name = "test-scanner"
        self.artifact.scanner_version = "1"
        self.artifact.scan_details = {"result": "clean"}
        self.artifact.state = Artifact.State.CLEAN
        self.artifact.save(update_fields=["state", "scanner_name", "scanner_version", "scan_details", "updated_at"])
        self.artifact.state = Artifact.State.APPROVED
        self.artifact.save(update_fields=["state", "updated_at"])
        self.review = ArtifactReview.objects.create(
            organization=self.organization, created_by=self.owner,
            quarantine_reference="opaque-server-reference",
            manifest_sha256="b" * 64,
            manifest_snapshot={"manifest_sha256": "b" * 64, "files": []},
            inspection_report={"approval_allowed": True},
            status=ArtifactReview.Status.APPROVED,
        )
        ArtifactReviewFile.objects.create(
            review=self.review, artifact=self.artifact, relative_path="data.csv",
            extension=".csv", size_bytes=8, sha256="a" * 64,
        )
        self.project = ResearchProject.objects.create(
            organization=self.organization, title="Target project", created_by=self.owner,
        )

    def request(self, **overrides):
        args = {
            "review_id": self.review.pk,
            "actor": self.owner,
            "destination_type": ArtifactPromotion.DestinationType.PROJECT,
            "destination_id": self.project.pk,
            "idempotency_key": "request-001",
            "manifest_sha256": self.review.manifest_sha256,
            "rationale": "Add reviewed source to the project.",
        }
        args.update(overrides)
        return request_promotion(**args)

    def test_creates_request_event_and_audit_without_copying(self):
        promotion, created = self.request()
        self.assertTrue(created)
        self.assertEqual(promotion.status, ArtifactPromotion.Status.REQUESTED)
        self.assertEqual(promotion.attempts, 0)
        self.assertEqual(promotion.events.count(), 1)
        self.assertTrue(AuditEvent.objects.filter(event_type="artifact_promotion.requested").exists())
        self.assertEqual(self.artifact.state, Artifact.State.APPROVED)

    def test_exact_replay_is_idempotent(self):
        first, created = self.request()
        second, replay_created = self.request()
        self.assertTrue(created)
        self.assertFalse(replay_created)
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(ArtifactPromotion.objects.count(), 1)
        self.assertEqual(first.events.count(), 1)

    def test_key_reuse_for_different_request_is_rejected(self):
        self.request()
        other_project = ResearchProject.objects.create(
            organization=self.organization, title="Another project", created_by=self.owner,
        )
        with self.assertRaises(ValidationError):
            self.request(destination_id=other_project.pk)

    def test_member_cannot_promote(self):
        with self.assertRaises(PermissionDenied):
            self.request(actor=self.member)

    def test_cross_tenant_destination_is_not_disclosed(self):
        foreign_project = ResearchProject.objects.create(
            organization=self.other_org, title="Foreign", created_by=self.other_owner,
        )
        with self.assertRaises(ValidationError):
            self.request(destination_id=foreign_project.pk)

    def test_unapproved_review_rejected(self):
        rejected = ArtifactReview.objects.create(
            organization=self.organization, created_by=self.owner,
            quarantine_reference="rejected-review",
            manifest_sha256="d" * 64,
            manifest_snapshot={"manifest_sha256": "d" * 64},
            inspection_report={"approval_allowed": False},
            status=ArtifactReview.Status.REJECTED,
        )
        with self.assertRaises(ValidationError):
            self.request(review_id=rejected.pk, manifest_sha256=rejected.manifest_sha256)

    def test_manifest_digest_must_match(self):
        with self.assertRaises(ValidationError):
            self.request(manifest_sha256="c" * 64)

    def test_missing_file_binding_rejected(self):
        unbound_review = ArtifactReview.objects.create(
            organization=self.organization, created_by=self.owner,
            quarantine_reference="approved-but-unbound",
            manifest_sha256="e" * 64,
            manifest_snapshot={"manifest_sha256": "e" * 64},
            inspection_report={"approval_allowed": True},
            status=ArtifactReview.Status.APPROVED,
        )
        with self.assertRaises(ValidationError):
            self.request(review_id=unbound_review.pk, manifest_sha256=unbound_review.manifest_sha256)

    def test_artifact_binding_must_still_be_approved_and_match(self):
        self.artifact.state = Artifact.State.REJECTED
        self.artifact.save(update_fields=["state"])
        with self.assertRaises(ValidationError):
            self.request()

    def test_event_records_are_append_only(self):
        promotion, _ = self.request()
        event = promotion.events.first()
        with self.assertRaises(ValidationError):
            event.save()
        with self.assertRaises(ValidationError):
            event.delete()

    def test_promotion_records_cannot_be_deleted_or_mutated(self):
        promotion, _ = self.request()
        with self.assertRaises(ValidationError):
            promotion.save()
        with self.assertRaises(ValidationError):
            promotion.delete()


    def test_archived_project_cannot_be_promotion_destination(self):
        archived = ResearchProject.objects.create(
            organization=self.organization, title="Archived destination",
            status=ResearchProject.Status.ARCHIVED, created_by=self.owner,
        )
        with self.assertRaises(ValidationError):
            self.request(destination_id=archived.pk)

    def test_archived_dataset_cannot_be_promotion_destination(self):
        archived_dataset = Dataset.objects.create(
            organization=self.organization, name="Archived target",
            status=Dataset.Status.ARCHIVED, created_by=self.owner,
        )
        with self.assertRaises(ValidationError):
            self.request(
                destination_type=ArtifactPromotion.DestinationType.DATASET,
                destination_id=archived_dataset.pk,
            )
