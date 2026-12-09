from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from apps.authn.services import create_api_key
from apps.organizations.models import Membership, Organization
from apps.projects.models import ResearchProject

User = get_user_model()


class ResearchExecutionTenantAPITests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.owner = User.objects.create_user(username="execution-api-owner")
        self.organization = Organization.objects.create(
            name="Execution API Lab",
            slug="execution-api-lab",
        )
        self.membership = Membership.objects.create(
            organization=self.organization,
            user=self.owner,
            role=Membership.Role.OWNER,
        )
        self.project = ResearchProject.objects.create(
            organization=self.organization,
            title="Execution API project",
            created_by=self.owner,
        )
        self.environment_url = (
            f"/api/v1/projects/{self.project.pk}/execution-environments/"
        )
        self.execution_url = f"/api/v1/projects/{self.project.pk}/executions/"
        self.client.force_authenticate(self.owner)

    def _api_key(self, scopes):
        return create_api_key(
            organization=self.organization,
            user=self.owner,
            name="execution API key",
            scopes=scopes,
        )[1]

    def test_scoped_api_key_can_list_and_create_same_tenant_environment(self):
        token = self._api_key(["projects.read", "projects.write"])
        self.client.force_authenticate(None)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")

        listing = self.client.get(self.environment_url)
        created = self.client.post(
            self.environment_url,
            {
                "name": "Scoped Python environment",
                "runtime": "python",
                "runtime_version": "3.12",
            },
            format="json",
        )
        executions = self.client.get(self.execution_url)

        self.assertEqual(listing.status_code, 200)
        self.assertEqual(listing.data["count"], 0)
        self.assertEqual(created.status_code, 201)
        self.assertEqual(executions.status_code, 200)
        self.assertEqual(executions.data["count"], 0)

    def test_api_key_cannot_read_execution_resources_in_another_organization(self):
        foreign_org = Organization.objects.create(
            name="Foreign Execution Lab",
            slug="foreign-execution-lab",
        )
        Membership.objects.create(
            organization=foreign_org,
            user=self.owner,
            role=Membership.Role.OWNER,
        )
        foreign_project = ResearchProject.objects.create(
            organization=foreign_org,
            title="Foreign execution project",
            created_by=self.owner,
        )
        token = self._api_key(["projects.read"])
        self.client.force_authenticate(None)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")

        environment_response = self.client.get(
            f"/api/v1/projects/{foreign_project.pk}/execution-environments/"
        )
        execution_response = self.client.get(
            f"/api/v1/projects/{foreign_project.pk}/executions/"
        )

        self.assertEqual(environment_response.status_code, 404)
        self.assertEqual(execution_response.status_code, 404)

    def test_membership_removal_denies_session_and_invalidates_api_key(self):
        token = self._api_key(["projects.read", "projects.write"])
        self.membership.is_active = False
        self.membership.save(update_fields=["is_active"])

        session_response = self.client.get(self.environment_url)
        self.client.force_authenticate(None)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
        key_response = self.client.get(self.environment_url)

        self.assertEqual(session_response.status_code, 404)
        self.assertEqual(key_response.status_code, 401)

    def test_auditor_demotion_blocks_session_write_and_invalidates_api_key(self):
        token = self._api_key(["projects.read", "projects.write"])
        self.membership.role = Membership.Role.AUDITOR
        self.membership.save(update_fields=["role"])

        session_response = self.client.post(
            self.environment_url,
            {
                "name": "Must not be created",
                "runtime": "python",
                "runtime_version": "3.12",
            },
            format="json",
        )
        self.client.force_authenticate(None)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
        key_response = self.client.get(self.environment_url)

        self.assertEqual(session_response.status_code, 403)
        self.assertEqual(key_response.status_code, 401)