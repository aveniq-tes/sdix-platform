import hashlib
import json

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from apps.artifact_reviews.services import create_review
from apps.authn.services import create_api_key
from apps.organizations.models import Membership, Organization
from .test_support import ArtifactFixtureMixin

User = get_user_model()


def build_manifest(files):
    manifest = {
        "manifest_version": 1, "status": "review_required", "files": files,
        "file_count": len(files), "total_size_bytes": sum(item["size_bytes"] for item in files),
        "source": "sandbox_output",
    }
    payload = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    manifest["manifest_sha256"] = hashlib.sha256(payload).hexdigest()
    return manifest


class ArtifactReviewAPITests(ArtifactFixtureMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.org = Organization.objects.create(name="Review API", slug="review-api")
        self.other_org = Organization.objects.create(name="Other lab", slug="other-lab")
        self.owner = User.objects.create_user(username="api-owner", password="Strong-password-123")
        self.auditor = User.objects.create_user(username="api-auditor", password="Strong-password-123")
        self.member = User.objects.create_user(username="api-member", password="Strong-password-123")
        self.other = User.objects.create_user(username="other-owner", password="Strong-password-123")
        Membership.objects.create(organization=self.org, user=self.owner, role="owner")
        Membership.objects.create(organization=self.org, user=self.auditor, role="auditor")
        Membership.objects.create(organization=self.org, user=self.member, role="member")
        Membership.objects.create(organization=self.other_org, user=self.other, role="owner")
        self.artifact, file_record = self.make_clean_artifact(
            organization=self.org, user=self.owner, path="data.csv"
        )
        self.manifest = build_manifest([file_record])
        self.report = {"status": "eligible_for_human_review", "approval_allowed": True,
                       "manifest_sha256": self.manifest["manifest_sha256"]}
        self.review = create_review(
            organization=self.org, actor=self.owner, quarantine_reference="private-opaque-ref",
            manifest=self.manifest, report=self.report,
            artifact_bindings={"data.csv": self.artifact},
        )
        self.client = APIClient()

    def _list_url(self, org=None):
        return f"/api/v1/organizations/{(org or self.org).pk}/artifact-reviews/"

    def _detail_url(self, review=None, org=None):
        return f"{self._list_url(org)}{(review or self.review).pk}/"

    def _decision_url(self, review=None, org=None):
        return f"{self._detail_url(review, org)}decision/"

    def test_privileged_member_can_list_and_filter_pending(self):
        self.client.force_authenticate(self.auditor)
        response = self.client.get(self._list_url(), {"status": "review_pending"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data["results"]), 1)
        self.assertEqual(response.data["results"][0]["status"], "review_pending")

    def test_regular_member_and_nonmember_cannot_read_queue(self):
        self.client.force_authenticate(self.member)
        self.assertEqual(self.client.get(self._list_url()).status_code, 404)
        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.get(self._list_url()).status_code, 404)

    def test_api_key_cannot_cross_organizations(self):
        _, token = create_api_key(organization=self.org, user=self.owner, name="read reviews",
                                  scopes=["artifact_reviews.read"])
        response = APIClient().get(self._list_url(self.other_org),
                                   HTTP_AUTHORIZATION=f"Bearer {token}")
        self.assertEqual(response.status_code, 404)

    def test_api_key_requires_scope(self):
        _, token = create_api_key(organization=self.org, user=self.owner, name="wrong scope",
                                  scopes=["projects.read"])
        response = APIClient().get(self._list_url(), HTTP_AUTHORIZATION=f"Bearer {token}")
        self.assertEqual(response.status_code, 403)

    def test_detail_does_not_expose_quarantine_reference(self):
        self.client.force_authenticate(self.owner)
        response = self.client.get(self._detail_url())
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("quarantine_reference", response.data)
        self.assertEqual(response.data["manifest_sha256"], self.review.manifest_sha256)
        self.assertNotIn("manifest_snapshot", response.data)
        self.assertNotIn("inspection_report", response.data)
        self.assertEqual(response.data["file_count"], 1)
        self.assertEqual(response.data["gate_status"], "eligible_for_human_review")

    def test_unbound_review_is_not_reported_as_approvable(self):
        manifest = build_manifest([dict(self.manifest["files"][0], path="unbound.csv")])
        review = create_review(
            organization=self.org, actor=self.owner, quarantine_reference="unbound-api-review",
            manifest=manifest,
            report={"status": "eligible_for_human_review", "approval_allowed": True,
                    "manifest_sha256": manifest["manifest_sha256"]},
        )
        self.client.force_authenticate(self.owner)
        response = self.client.get(self._detail_url(review=review))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["status"], "blocked")
        self.assertFalse(response.data["approval_allowed"])

    def test_approval_allowed_reflects_current_scanner_state(self):
        self.artifact.state = "rejected"
        self.artifact.save(update_fields=["state", "updated_at"])
        self.client.force_authenticate(self.owner)
        response = self.client.get(self._detail_url())
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data["approval_allowed"])

    def test_auditor_can_approve_with_digest_and_reason(self):
        self.client.force_authenticate(self.auditor)
        response = self.client.post(self._decision_url(), {
            "decision": "approve", "reason": "Reviewed output and accepted.",
            "manifest_sha256": self.review.manifest_sha256,
        }, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["status"], "approved")
        self.artifact.refresh_from_db()
        self.assertEqual(self.artifact.state, "approved")

    def test_decision_requires_reason_and_exact_digest(self):
        self.client.force_authenticate(self.auditor)
        missing_reason = self.client.post(self._decision_url(), {
            "decision": "reject", "manifest_sha256": self.review.manifest_sha256,
        }, format="json")
        self.assertEqual(missing_reason.status_code, 400)
        mismatch = self.client.post(self._decision_url(), {
            "decision": "approve", "reason": "Review", "manifest_sha256": "0" * 64,
        }, format="json")
        self.assertEqual(mismatch.status_code, 400)

    def test_member_cannot_decide(self):
        self.client.force_authenticate(self.member)
        response = self.client.post(self._decision_url(), {
            "decision": "reject", "reason": "Not accepted.",
            "manifest_sha256": self.review.manifest_sha256,
        }, format="json")
        self.assertEqual(response.status_code, 404)

    def test_review_is_org_scoped_on_detail(self):
        self.client.force_authenticate(self.owner)
        self.assertEqual(self.client.get(self._detail_url(org=self.other_org)).status_code, 404)

    def test_invalid_status_filter_is_rejected(self):
        self.client.force_authenticate(self.owner)
        response = self.client.get(self._list_url(), {"status": "unknown"})
        self.assertEqual(response.status_code, 400)

    def test_api_key_can_read_detail_with_read_scope(self):
        _, token = create_api_key(organization=self.org, user=self.owner, name="review detail",
                                  scopes=["artifact_reviews.read"])
        response = APIClient().get(self._detail_url(), HTTP_AUTHORIZATION=f"Bearer {token}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["id"], str(self.review.pk))

    def test_api_key_write_scope_can_decide(self):
        _, token = create_api_key(organization=self.org, user=self.owner, name="review decision",
                                  scopes=["artifact_reviews.write"])
        response = APIClient().post(
            self._decision_url(),
            {"decision": "reject", "reason": "Rejected after review.",
             "manifest_sha256": self.review.manifest_sha256},
            format="json", HTTP_AUTHORIZATION=f"Bearer {token}",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["status"], "rejected")
        self.artifact.refresh_from_db()
        self.assertEqual(self.artifact.state, "rejected")

    def test_blocked_review_cannot_be_approved_via_api(self):
        blocked_manifest = build_manifest([{
            "path": "blocked.csv", "extension": ".csv", "size_bytes": 1, "sha256": "e" * 64
        }])
        blocked = create_review(
            organization=self.org, actor=self.owner, quarantine_reference="private-blocked-ref",
            manifest=blocked_manifest,
            report={"status": "blocked_scan", "approval_allowed": False,
                    "manifest_sha256": blocked_manifest["manifest_sha256"]},
        )
        self.client.force_authenticate(self.auditor)
        response = self.client.post(
            self._decision_url(review=blocked),
            {"decision": "approve", "reason": "Attempted override.",
             "manifest_sha256": blocked.manifest_sha256},
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        blocked.refresh_from_db()
        self.assertEqual(blocked.status, "blocked")

    def test_list_response_is_compact_and_does_not_include_payloads(self):
        self.client.force_authenticate(self.owner)
        response = self.client.get(self._list_url())
        self.assertEqual(response.status_code, 200)
        item = response.data["results"][0]
        self.assertEqual(item["gate_status"], "eligible_for_human_review")
        self.assertEqual(item["event_count"], 1)
        self.assertNotIn("manifest_snapshot", item)
        self.assertNotIn("inspection_report", item)
        self.assertNotIn("events", item)


from apps.artifact_reviews.models import ArtifactPromotion
from apps.artifact_reviews.services import decide_review
from apps.projects.models import ResearchProject


class ArtifactPromotionAPITests(ArtifactFixtureMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.org = Organization.objects.create(name="Promotion API Lab", slug="promotion-api-lab")
        self.other_org = Organization.objects.create(name="Foreign Promotion Lab", slug="foreign-promotion-lab")
        self.owner = User.objects.create_user(username="promotion-api-owner", password="Strong-password-123")
        self.auditor = User.objects.create_user(username="promotion-api-auditor", password="Strong-password-123")
        self.member = User.objects.create_user(username="promotion-api-member", password="Strong-password-123")
        self.foreign_owner = User.objects.create_user(username="promotion-foreign-owner", password="Strong-password-123")
        Membership.objects.create(organization=self.org, user=self.owner, role="owner")
        Membership.objects.create(organization=self.org, user=self.auditor, role="auditor")
        Membership.objects.create(organization=self.org, user=self.member, role="member")
        Membership.objects.create(organization=self.other_org, user=self.foreign_owner, role="owner")
        self.artifact, file_record = self.make_clean_artifact(
            organization=self.org, user=self.owner, path="promote.csv"
        )
        manifest = build_manifest([file_record])
        report = {
            "status": "eligible_for_human_review",
            "approval_allowed": True,
            "manifest_sha256": manifest["manifest_sha256"],
        }
        self.review = create_review(
            organization=self.org, actor=self.owner, quarantine_reference="private-prom-ref",
            manifest=manifest, report=report,
            artifact_bindings={"promote.csv": self.artifact},
        )
        decide_review(
            review_id=self.review.pk, actor=self.auditor, decision="approve",
            reason="Approved for promotion tests.",
            manifest_sha256=self.review.manifest_sha256,
        )
        self.project = ResearchProject.objects.create(
            organization=self.org, title="Promotion destination", created_by=self.owner,
        )
        self.foreign_project = ResearchProject.objects.create(
            organization=self.other_org, title="Foreign destination", created_by=self.foreign_owner,
        )
        self.client = APIClient()
        self.url = f"/api/v1/organizations/{self.org.pk}/artifact-reviews/{self.review.pk}/promotions/"

    def payload(self, **overrides):
        data = {
            "destination_type": "project",
            "destination_id": str(self.project.pk),
            "idempotency_key": "api-promotion-001",
            "manifest_sha256": self.review.manifest_sha256,
            "rationale": "Transfer approved artifact to the private research project.",
        }
        data.update(overrides)
        return data

    def test_owner_can_request_private_promotion(self):
        self.client.force_authenticate(self.owner)
        response = self.client.post(self.url, self.payload(), format="json")
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["status"], "requested")
        self.assertNotIn("quarantine_reference", response.data)
        self.assertNotIn("storage_path", response.data)
        self.assertEqual(ArtifactPromotion.objects.count(), 1)

    def test_request_replay_returns_existing_record(self):
        self.client.force_authenticate(self.owner)
        first = self.client.post(self.url, self.payload(), format="json")
        second = self.client.post(self.url, self.payload(), format="json")
        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(first.data["id"], second.data["id"])
        self.assertEqual(ArtifactPromotion.objects.count(), 1)

    def test_member_cannot_request_promotion(self):
        self.client.force_authenticate(self.member)
        response = self.client.post(self.url, self.payload(), format="json")
        self.assertEqual(response.status_code, 404)

    def test_auditor_cannot_request_promotion(self):
        self.client.force_authenticate(self.auditor)
        response = self.client.post(self.url, self.payload(), format="json")
        self.assertEqual(response.status_code, 403)

    def test_cross_tenant_destination_is_rejected(self):
        self.client.force_authenticate(self.owner)
        response = self.client.post(
            self.url, self.payload(destination_id=str(self.foreign_project.pk)), format="json"
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(ArtifactPromotion.objects.count(), 0)

    def test_api_key_requires_promotion_scope(self):
        _, token = create_api_key(
            organization=self.org, user=self.owner, name="review-only",
            scopes=["artifact_reviews.read"],
        )
        response = APIClient().post(
            self.url, self.payload(), format="json",
            HTTP_AUTHORIZATION=f"Bearer {token}",
        )
        self.assertEqual(response.status_code, 403)

    def test_scoped_api_key_can_request_promotion(self):
        _, token = create_api_key(
            organization=self.org, user=self.owner, name="promotion-writer",
            scopes=["artifact_promotions.write"],
        )
        response = APIClient().post(
            self.url, self.payload(), format="json",
            HTTP_AUTHORIZATION=f"Bearer {token}",
        )
        self.assertEqual(response.status_code, 201, response.data)

    def test_api_key_is_tenant_bound(self):
        _, token = create_api_key(
            organization=self.org, user=self.owner, name="tenant-bound-promotion",
            scopes=["artifact_promotions.write"],
        )
        foreign_url = f"/api/v1/organizations/{self.other_org.pk}/artifact-reviews/{self.review.pk}/promotions/"
        response = APIClient().post(
            foreign_url, self.payload(), format="json",
            HTTP_AUTHORIZATION=f"Bearer {token}",
        )
        self.assertEqual(response.status_code, 404)
