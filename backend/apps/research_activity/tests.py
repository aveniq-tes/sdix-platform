from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.authn.services import create_api_key
from apps.datasets.models import Dataset, DatasetVersion
from apps.organizations.models import Membership, Organization
from apps.projects.models import ProjectDataset, ResearchProject
from .models import ResearchActivity

User = get_user_model()


class ResearchActivityAPITests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.owner = User.objects.create_user(
            username="activity-owner",
            password="Strong-test-password-123",
        )
        self.other = User.objects.create_user(
            username="activity-outsider",
            password="Strong-test-password-123",
        )
        self.organization = Organization.objects.create(
            name="Activity Research Lab",
            slug="activity-research-lab",
        )
        Membership.objects.create(
            organization=self.organization,
            user=self.owner,
            role=Membership.Role.OWNER,
        )
        self.dataset = Dataset.objects.create(
            organization=self.organization,
            name="Water samples",
            created_by=self.owner,
        )
        self.version = DatasetVersion.objects.create(
            dataset=self.dataset,
            version_number=1,
            record_count=10,
            created_by=self.owner,
        )
        self.project = ResearchProject.objects.create(
            organization=self.organization,
            title="Water quality study",
            created_by=self.owner,
        )
        self.client.force_authenticate(self.owner)
        self.url = f"/api/v1/projects/{self.project.pk}/activities/"

    def test_researcher_can_create_and_list_typed_protocol(self):
        response = self.client.post(
            self.url,
            {
                "activity_type": "protocol",
                "title": "Water sampling protocol",
                "content": "Samples are collected at fixed points.",
                "details": {
                    "method": "Repeated field sampling",
                    "procedure": "Collect three samples at each site.",
                    "materials": ["Sterile bottles", "Cooler"],
                },
                "occurred_at": timezone.now().isoformat(),
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["activity_type"], "protocol")
        self.assertEqual(response.data["recorded_by"], self.owner.username)

        listing = self.client.get(self.url)
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(listing.data["count"], 1)

    def test_observation_requires_conditions_and_observation(self):
        response = self.client.post(
            self.url,
            {
                "activity_type": "observation",
                "title": "River appearance",
                "details": {"observation": "Water was cloudy."},
                "occurred_at": timezone.now().isoformat(),
            },
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("details", response.data)

    def test_dataset_evidence_must_be_pinned_to_project(self):
        response = self.client.post(
            self.url,
            {
                "activity_type": "note",
                "title": "Dataset review",
                "content": "Review of the first collection.",
                "details": {},
                "occurred_at": timezone.now().isoformat(),
                "dataset_version_id": str(self.version.pk),
            },
            format="json",
        )
        self.assertEqual(response.status_code, 404)

        ProjectDataset.objects.create(
            project=self.project,
            dataset_version=self.version,
            added_by=self.owner,
        )
        linked = self.client.post(
            self.url,
            {
                "activity_type": "note",
                "title": "Dataset review",
                "content": "Review of the first collection.",
                "details": {},
                "occurred_at": timezone.now().isoformat(),
                "dataset_version_id": str(self.version.pk),
            },
            format="json",
        )
        self.assertEqual(linked.status_code, 201)

    def test_correction_must_reference_an_activity_in_same_project(self):
        original = ResearchActivity.objects.create(
            project=self.project,
            activity_type=ResearchActivity.ActivityType.NOTE,
            title="Initial note",
            content="Initial observation.",
            details={},
            occurred_at=timezone.now(),
            recorded_by=self.owner,
        )
        correction = self.client.post(
            self.url,
            {
                "activity_type": "note",
                "title": "Corrected note",
                "content": "The earlier note contained a transcription error.",
                "details": {},
                "occurred_at": timezone.now().isoformat(),
                "supersedes_id": str(original.pk),
            },
            format="json",
        )
        self.assertEqual(correction.status_code, 201)
        self.assertEqual(correction.data["supersedes_id"], str(original.pk))
        self.assertEqual(original.corrections.count(), 1)

    def test_non_member_cannot_access_project_activities(self):
        self.client.force_authenticate(self.other)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 404)

    def test_auditor_cannot_create_activity(self):
        auditor = User.objects.create_user(
            username="activity-auditor",
            password="Strong-test-password-123",
        )
        Membership.objects.create(
            organization=self.organization,
            user=auditor,
            role=Membership.Role.AUDITOR,
        )
        self.client.force_authenticate(auditor)
        response = self.client.post(
            self.url,
            {
                "activity_type": "note",
                "title": "Not allowed",
                "content": "Read-only user.",
                "details": {},
                "occurred_at": timezone.now().isoformat(),
            },
            format="json",
        )
        self.assertEqual(response.status_code, 403)

    def test_activity_cannot_be_edited_or_deleted(self):
        activity = ResearchActivity.objects.create(
            project=self.project,
            activity_type=ResearchActivity.ActivityType.NOTE,
            title="Immutable note",
            content="Preserve this record.",
            details={},
            occurred_at=timezone.now(),
            recorded_by=self.owner,
        )
        activity.title = "Changed title"
        with self.assertRaises(ValidationError):
            activity.save()
        with self.assertRaises(ValidationError):
            activity.delete()

    def test_scoped_api_key_can_access_same_project_activity(self):
        _, token = create_api_key(
            organization=self.organization,
            user=self.owner,
            name="research activity key",
            scopes=["projects.read", "projects.write"],
        )
        self.client.force_authenticate(None)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")

        listing = self.client.get(self.url)
        created = self.client.post(
            self.url,
            {
                "activity_type": "note",
                "title": "API-key research note",
                "content": "A tenant-scoped API-key request.",
                "details": {},
                "occurred_at": timezone.now().isoformat(),
            },
            format="json",
        )

        self.assertEqual(listing.status_code, 200)
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.data["recorded_by"], self.owner.username)

    def test_api_key_cannot_read_activity_in_another_organization(self):
        foreign_org = Organization.objects.create(
            name="Foreign Activity Lab",
            slug="foreign-activity-lab",
        )
        Membership.objects.create(
            organization=foreign_org,
            user=self.owner,
            role=Membership.Role.OWNER,
        )
        foreign_project = ResearchProject.objects.create(
            organization=foreign_org,
            title="Foreign activity project",
            created_by=self.owner,
        )
        _, token = create_api_key(
            organization=self.organization,
            user=self.owner,
            name="organization-bound activity key",
            scopes=["projects.read"],
        )
        self.client.force_authenticate(None)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")

        response = self.client.get(
            f"/api/v1/projects/{foreign_project.pk}/activities/"
        )

        self.assertEqual(response.status_code, 404)

    def test_membership_removal_hides_activities_and_auditor_demotion_blocks_writes(self):
        Membership.objects.filter(
            organization=self.organization,
            user=self.owner,
        ).update(is_active=False)
        self.assertEqual(self.client.get(self.url).status_code, 404)

        Membership.objects.filter(
            organization=self.organization,
            user=self.owner,
        ).update(is_active=True, role=Membership.Role.AUDITOR)
        response = self.client.post(
            self.url,
            {
                "activity_type": "note",
                "title": "Auditor write attempt",
                "content": "Must remain read-only.",
                "details": {},
                "occurred_at": timezone.now().isoformat(),
            },
            format="json",
        )

        self.assertEqual(response.status_code, 403)
        self.assertFalse(
            ResearchActivity.objects.filter(title="Auditor write attempt").exists()
        )
