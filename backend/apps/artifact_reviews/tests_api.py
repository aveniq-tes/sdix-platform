from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient
from apps.artifact_reviews.models import ArtifactReview
from apps.artifact_reviews.services import create_review
from apps.organizations.models import Membership, Organization

class ArtifactReviewAPITests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.org = Organization.objects.create(name="API Lab", slug="api-lab")
        self.other_org = Organization.objects.create(name="Other Lab", slug="other-lab")
        self.owner = User.objects.create_user(username="api-owner", password="pw")
        self.member = User.objects.create_user(username="api-member", password="pw")
        self.outsider = User.objects.create_user(username="api-outsider", password="pw")
        Membership.objects.create(organization=self.org,user=self.owner,role="owner")
        Membership.objects.create(organization=self.org,user=self.member,role="member")
        Membership.objects.create(organization=self.other_org,user=self.outsider,role="owner")
        self.manifest={"manifest_sha256":"a"*64,"files":[]}
        self.report={"status":"eligible_for_human_review","approval_allowed":True,"manifest_sha256":"a"*64}
        self.review=create_review(organization=self.org,actor=self.owner,quarantine_reference="private-location",manifest=self.manifest,report=self.report)
        self.client=APIClient()
    def test_member_can_list_and_detail_without_private_ref(self):
        self.client.force_authenticate(self.member)
        response=self.client.get(f"/api/v1/organizations/{self.org.pk}/artifact-reviews/")
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.data["count"],1)
        self.assertNotIn("quarantine_reference",response.data["results"][0])
        detail=self.client.get(f"/api/v1/artifact-reviews/{self.review.pk}/")
        self.assertEqual(detail.status_code,200)
        self.assertNotIn("quarantine_reference",detail.data)
    def test_other_org_cannot_access(self):
        self.client.force_authenticate(self.outsider)
        self.assertEqual(self.client.get(f"/api/v1/artifact-reviews/{self.review.pk}/").status_code,404)
        self.assertEqual(self.client.get(f"/api/v1/organizations/{self.org.pk}/artifact-reviews/").status_code,404)
    def test_member_cannot_decide(self):
        self.client.force_authenticate(self.member)
        response=self.client.post(f"/api/v1/artifact-reviews/{self.review.pk}/decision/",{"decision":"approve","reason":"Reviewed","manifest_sha256":"a"*64},format="json")
        self.assertEqual(response.status_code,403)
        self.review.refresh_from_db()
        self.assertEqual(self.review.status,ArtifactReview.Status.REVIEW_PENDING)
    def test_owner_decision(self):
        self.client.force_authenticate(self.owner)
        response=self.client.post(f"/api/v1/artifact-reviews/{self.review.pk}/decision/",{"decision":"approve","reason":"Validated data","manifest_sha256":"a"*64},format="json)
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.data["status"],ArtifactReview.Status.APPROVED)
    def test_bad_digest_and_blank_reason_rejected(self):
        self.client.force_authenticate(self.owner)
        url=f"/api/v1/artifact-reviews/{self.review.pk}/decision/"
        self.assertEqual(self.client.post(url,{"decision":"approve","reason":"ok","manifest_sha256":"z"*64},format="json").status_code,400)
        self.assertEqual(self.client.post(url,{"decision":"approve","reason":"  ","manifest_sha256":"a"*64},format="json").status_code,400)
