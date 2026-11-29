from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from apps.authn.services import create_api_key
from apps.organizations.models import Membership, Organization
from .services import create_review

User = get_user_model()


class ArtifactReviewAPITests(TestCase):
    def setUp(self):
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
        self.manifest = {"manifest_sha256": "e" * 64, "files": [{"path": "data.csv", "sha256": "f" * 64}]}
        self.report = {"status": "eligible_for_human_review", "approval_allowed": True, "manifest_sha256": "e" * 64}
        self.review = create_review(
            organization=self.org, actor=self.owner, quarantine_reference="private-opaque-ref",
            manifest=self.manifest, report=self.report,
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
        key, token = create_api_key(organization=self.org, user=self.owner, name="read reviews", scopes=["artifact_reviews.read"])
        response = APIClient().get(self._list_url(self.other_org), HTTP_AUTHORIZATION=f"Bearer {token}")
        self.assertEqual(response.status_code, 404)

    def test_api_key_requires_scope(self):
        key, token = create_api_key(organization=self.org, user=self.owner, name="wrong scope", scopes=["projects.read"])
        response = APIClient().get(self._list_url(), HTTP_AUTHORIZATION=f"Bearer {token}")
        self.assertEqual(response.status_code, 403)

    def test_detail_does_not_expose_quarantine_reference(self):
        self.client.force_authenticate(self.owner)
        response = self.client.get(self._detail_url())
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("quarantine_reference", response.data)
        self.assertEqual(response.data["manifest_sha256"], self.review.manifest_sha256)

    def test_auditor_can_approve_with_digest_and_reason(self):
        self.client.force_authenticate(self.auditor)
        response = self.client.post(self._decision_url(), {
            "decision": "approve", "reason": "Reviewed output and accepted.",
            "manifest_sha256": self.review.manifest_sha256,
        }, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["status"], "approved")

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
