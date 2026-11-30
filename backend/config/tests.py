from unittest.mock import patch

from django.test import TestCase
from config.settings import database_ssl_required


class HealthEndpointTests(TestCase):
    def test_liveness_endpoint_is_lightweight(self):
        with patch("config.urls.connection.ensure_connection", side_effect=AssertionError("liveness must not check database")):
            response = self.client.get("/health/live/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok", "service": "sdix-platform"})

    def test_legacy_health_endpoint_remains_liveness(self):
        response = self.client.get("/health/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "ok")

    def test_readiness_reports_database_and_cache(self):
        response = self.client.get("/health/ready/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "ready")
        self.assertEqual(response.json()["checks"], {"database": "ok", "cache": "ok"})

    def test_readiness_returns_503_when_database_is_unavailable(self):
        with patch("config.urls.connection.ensure_connection", side_effect=RuntimeError("database unavailable")):
            response = self.client.get("/health/ready/")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["status"], "not_ready")
        self.assertEqual(response.json()["checks"]["database"], "error")

    def test_readiness_returns_503_when_cache_is_unavailable(self):
        with patch("config.urls.cache.set", side_effect=RuntimeError("cache unavailable")):
            response = self.client.get("/health/ready/")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["status"], "not_ready")
        self.assertEqual(response.json()["checks"]["cache"], "error")


from io import StringIO

from django.conf import settings
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.core.management import call_command, CommandError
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
        self.assertEqual(self.client.get("/admin/").status_code, 404)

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
        call_command("setup_cms_totp", username=self.staff.username, stdout=output)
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
        call_command(
            "confirm_cms_totp",
            username=self.staff.username,
            token=str(totp(device.bin_key)),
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


class DatabaseSSLConfigurationTests(TestCase):
    def test_production_always_requires_database_tls(self):
        for override in ("false", "0", "no", ""):
            self.assertTrue(database_ssl_required(debug_mode=False, override=override))

    def test_debug_mode_can_opt_out_for_local_or_test_database(self):
        self.assertFalse(database_ssl_required(debug_mode=True, override="false"))
        self.assertFalse(database_ssl_required(debug_mode=True, override="0"))

    def test_debug_mode_can_still_require_tls(self):
        self.assertTrue(database_ssl_required(debug_mode=True, override="true"))
        self.assertTrue(database_ssl_required(debug_mode=True, override="1"))


class CMSOTPLoginIntegrationTests(TestCase):
    def setUp(self):
        self.staff = User.objects.create_user(
            username="cms-otp-login",
            password="Strong-cms-password-123",
            is_staff=True,
            is_active=True,
        )
        self.device = TOTPDevice.objects.create(
            user=self.staff,
            name="CMS test authenticator",
            confirmed=True,
        )
        self.login_url = f"/{settings.SDIX_CMS_PATH}login/"
        self.cms_url = f"/{settings.SDIX_CMS_PATH}"

    def test_password_only_login_does_not_create_verified_admin_session(self):
        response = self.client.post(self.login_url, {
            "username": self.staff.username,
            "password": "Strong-cms-password-123",
        }, follow=True)
        self.assertNotEqual(response.status_code, 500)
        cms_response = self.client.get(self.cms_url)
        self.assertNotEqual(cms_response.status_code, 200)

    def test_valid_password_and_totp_admit_staff(self):
        response = self.client.post(self.login_url, {
            "username": self.staff.username,
            "password": "Strong-cms-password-123",
            "otp_token": str(totp(self.device.bin_key)),
        }, follow=True)
        self.assertNotEqual(response.status_code, 500)
        cms_response = self.client.get(self.cms_url)
        self.assertEqual(cms_response.status_code, 200)
        self.assertTrue(cms_response.wsgi_request.user.is_authenticated)
        self.assertTrue(cms_response.wsgi_request.user.is_verified())
