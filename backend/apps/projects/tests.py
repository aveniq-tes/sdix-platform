from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from apps.datasets.models import Dataset, DatasetVersion
from apps.organizations.models import Membership, Organization
from .models import ProjectDataset, ResearchProject

User = get_user_model()


class ResearchProjectAPITests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.owner = User.objects.create_user(
            username="research-owner",
            password="Strong-test-password-123",
        )
        self.other = User.objects.create_user(
            username="other-researcher",
            password="Strong-test-password-123",
        )
        self.organization = Organization.objects.create(
            name="Research Lab",
            slug="research-lab",
        )
        Membership.objects.create(
            organization=self.organization,
            user=self.owner,
            role=Membership.Role.OWNER,
        )
        self.dataset = Dataset.objects.create(
            organization=self.organization,
            name="Field measurements",
            created_by=self.owner,
        )
        self.version = DatasetVersion.objects.create(
            dataset=self.dataset,
            version_number=1,
            record_count=12,
            created_by=self.owner,
        )
        self.client.force_authenticate(self.owner)

    def test_member_can_create_and_list_research_project(self):
        response = self.client.post(
            f"/api/v1/organizations/{self.organization.pk}/projects/",
            {
                "title": "Water quality study",
                "research_question": "How does seasonal rainfall affect water quality?",
                "objectives": ["Compare seasonal samples", "Document collection methods"],
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["status"], ResearchProject.Status.PLANNING)
        self.assertEqual(response.data["dataset_count"], 0)

        listing = self.client.get(
            f"/api/v1/organizations/{self.organization.pk}/projects/"
        )
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(listing.data["count"], 1)
        self.assertEqual(listing.data["results"][0]["dataset_count"], 0)

    def test_project_can_pin_an_exact_dataset_version(self):
        project = ResearchProject.objects.create(
            organization=self.organization,
            title="Water quality study",
            created_by=self.owner,
        )
        response = self.client.post(
            f"/api/v1/projects/{project.pk}/datasets/",
            {
                "dataset_version_id": str(self.version.pk),
                "purpose": "Baseline measurements",
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["version_number"], 1)
        self.assertEqual(ProjectDataset.objects.filter(project=project).count(), 1)

    def test_duplicate_dataset_version_link_returns_validation_error(self):
        project = ResearchProject.objects.create(
            organization=self.organization,
            title="Water quality study",
            created_by=self.owner,
        )
        url = f"/api/v1/projects/{project.pk}/datasets/"
        payload = {"dataset_version_id": str(self.version.pk)}

        first = self.client.post(url, payload, format="json")
        duplicate = self.client.post(url, payload, format="json")

        self.assertEqual(first.status_code, 201)
        self.assertEqual(duplicate.status_code, 400)
        self.assertEqual(ProjectDataset.objects.filter(project=project).count(), 1)

    def test_project_cannot_reference_another_organisations_dataset(self):
        foreign_org = Organization.objects.create(
            name="Other Lab",
            slug="other-lab",
        )
        Membership.objects.create(
            organization=foreign_org,
            user=self.owner,
            role=Membership.Role.MEMBER,
        )
        foreign_dataset = Dataset.objects.create(
            organization=foreign_org,
            name="Private measurements",
            created_by=self.owner,
        )
        foreign_version = DatasetVersion.objects.create(
            dataset=foreign_dataset,
            version_number=1,
            created_by=self.owner,
        )
        project = ResearchProject.objects.create(
            organization=self.organization,
            title="Local study",
            created_by=self.owner,
        )

        response = self.client.post(
            f"/api/v1/projects/{project.pk}/datasets/",
            {"dataset_version_id": str(foreign_version.pk)},
            format="json",
        )
        self.assertEqual(response.status_code, 404)
        self.assertFalse(ProjectDataset.objects.filter(project=project).exists())

    def test_auditor_cannot_create_project(self):
        auditor = User.objects.create_user(
            username="project-auditor",
            password="Strong-test-password-123",
        )
        Membership.objects.create(
            organization=self.organization,
            user=auditor,
            role=Membership.Role.AUDITOR,
        )
        self.client.force_authenticate(auditor)
        response = self.client.post(
            f"/api/v1/organizations/{self.organization.pk}/projects/",
            {"title": "Not permitted"},
            format="json",
        )
        self.assertEqual(response.status_code, 403)

    def test_non_member_cannot_read_projects(self):
        self.client.force_authenticate(self.other)
        response = self.client.get(
            f"/api/v1/organizations/{self.organization.pk}/projects/"
        )
        self.assertEqual(response.status_code, 404)
