from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from apps.authn.services import create_api_key
from apps.organizations.models import Membership, Organization

User = get_user_model()


class OrganizationTenantSecurityTests(TestCase):
    def setUp(self):
        self.client = APIClient()

        self.user = User.objects.create_user(
            username='multi-org-user',
            password='Strong-test-password-123',
            email='multi-org@example.com',
        )

        self.org_a = Organization.objects.create(
            name='Alpha Organization',
            slug='alpha-organization',
        )
        self.org_b = Organization.objects.create(
            name='Beta Organization',
            slug='beta-organization',
        )

        Membership.objects.create(
            organization=self.org_a,
            user=self.user,
            role=Membership.Role.OWNER,
        )
        Membership.objects.create(
            organization=self.org_b,
            user=self.user,
            role=Membership.Role.MEMBER,
        )

        self.key, self.token = create_api_key(
            organization=self.org_a,
            user=self.user,
            name='Alpha API Key',
            scopes=['organizations.read'],
        )

        self.client.credentials(
            HTTP_AUTHORIZATION=f'Bearer {self.token}'
        )

    def test_api_key_organization_list_does_not_expose_other_organizations(self):
        response = self.client.get('/api/v1/organizations/')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Alpha Organization')
        self.assertNotContains(response, 'Beta Organization')

    def test_api_key_cannot_list_members_of_another_organization(self):
        response = self.client.get(
            f'/api/v1/organizations/{self.org_b.pk}/members/'
        )

        self.assertEqual(response.status_code, 404)
