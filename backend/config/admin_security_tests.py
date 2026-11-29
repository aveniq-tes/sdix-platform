from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

User = get_user_model()


class HiddenCMSAccessTests(TestCase):
    def setUp(self):
        self.staff = User.objects.create_user(
            username="cms-staff",
            password="Strong-cms-password-123",
            is_staff=True,
        )

    def test_legacy_admin_path_is_not_exposed(self):
        response = self.client.get("/admin/")
        self.assertEqual(response.status_code, 404)

    def test_cms_requires_authentication(self):
        response = self.client.get(f"/{settings.SDIX_CMS_PATH}")
        self.assertIn(response.status_code, (302, 403))
        self.assertNotEqual(response.status_code, 200)

    def test_authenticated_staff_without_otp_is_not_admitted(self):
        self.client.force_login(self.staff)
        response = self.client.get("/secure-console/")
        self.assertIn(response.status_code, (302, 403))
        self.assertNotEqual(response.status_code, 200)

    def test_non_staff_user_cannot_access_cms(self):
        user = User.objects.create_user(
            username="ordinary-user",
            password="Strong-user-password-123",
        )
        self.client.force_login(user)
        response = self.client.get("/secure-console/")
        self.assertIn(response.status_code, (302, 403))
        self.assertNotEqual(response.status_code, 200)
