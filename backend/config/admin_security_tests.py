from io import StringIO

from django.conf import settings
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.core.management import call_command, CommandError
from django.test import TestCase
from django_otp.admin import OTPAdminSite
from django_otp.oath import totp
from django_otp.plugins.otp_totp.models import TOTPDevice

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
        response = self.client.get(f"/{settings.SDIX_CMS_PATH}")
        self.assertIn(response.status_code, (302, 403))
        self.assertNotEqual(response.status_code, 200)

    def test_non_staff_user_cannot_access_cms(self):
        user = User.objects.create_user(
            username="ordinary-user",
            password="Strong-user-password-123",
        )
        self.client.force_login(user)
        response = self.client.get(f"/{settings.SDIX_CMS_PATH}")
        self.assertIn(response.status_code, (302, 403))
        self.assertNotEqual(response.status_code, 200)

    def test_default_admin_site_is_otp_enforcing(self):
        self.assertIsInstance(admin.site, OTPAdminSite)
        self.assertIn("otp_token", admin.site.login_form.base_fields)


class CMSAuthenticatorProvisioningTests(TestCase):
    def setUp(self):
        self.staff = User.objects.create_user(
            username="cms-enrollment-staff",
            password="Strong-cms-password-123",
            is_staff=True,
        )

    def test_setup_command_creates_unconfirmed_device_and_outputs_uri(self):
        output = StringIO()
        call_command(
            "setup_cms_totp",
            username=self.staff.username,
            stdout=output,
        )
        device = TOTPDevice.objects.get(user=self.staff)
        self.assertFalse(device.confirmed)
        self.assertIn("otpauth://totp/", output.getvalue())
        self.assertIn(device.config_url, output.getvalue())

    def test_setup_command_rejects_non_staff_users(self):
        user = User.objects.create_user(username="regular", password="Strong-password-123")
        with self.assertRaises(CommandError):
            call_command("setup_cms_totp", username=user.username, stdout=StringIO())

    def test_confirmation_requires_a_valid_current_code(self):
        device = TOTPDevice.objects.create(
            user=self.staff,
            name="SDIX CMS authenticator",
            confirmed=False,
        )
        valid_token = str(totp(device.bin_key))
        call_command(
            "confirm_cms_totp",
            username=self.staff.username,
            token=valid_token,
            stdout=StringIO(),
        )
        device.refresh_from_db()
        self.assertTrue(device.confirmed)

    def test_invalid_confirmation_does_not_confirm_device(self):
        TOTPDevice.objects.create(
            user=self.staff,
            name="SDIX CMS authenticator",
            confirmed=False,
        )
        with self.assertRaises(CommandError):
            call_command(
                "confirm_cms_totp",
                username=self.staff.username,
                token="000000",
                stdout=StringIO(),
            )
        self.assertFalse(TOTPDevice.objects.get(user=self.staff).confirmed)
