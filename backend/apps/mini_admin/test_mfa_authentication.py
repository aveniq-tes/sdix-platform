import base64
import hashlib
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from .constants import (
    MINI_ADMIN_ACCESS_GROUP,
    MINI_ADMIN_COOKIE_NAME,
    MINI_ADMIN_COOKIE_PATH,
)
from .mfa import (
    MFA_SESSION_VERSION_KEY,
    PENDING_MFA_SESSION_KEY,
    begin_enrollment,
    confirm_enrollment,
    totp_code,
)
from .models import AdminMFADevice, AdminMFARecoveryCode, MiniAdminAuditLog

User = get_user_model()
TEST_KEY = base64.urlsafe_b64encode(b"m" * 32).decode("ascii").rstrip("=")
TEST_CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "mini-admin-mfa-authentication-tests",
    }
}


@override_settings(
    MINI_ADMIN_MFA_ENCRYPTION_KEY=TEST_KEY,
    MINI_ADMIN_MFA_CHALLENGE_SECONDS=300,
    CACHES=TEST_CACHES,
)
class MFAAuthenticationFlowTests(TestCase):
    def setUp(self):
        cache.clear()

    def create_user(self, username="mfa-admin", *, staff=False, groups=()):
        user = User.objects.create_user(
            username=username,
            email=f"{username}@example.test",
            password="Correct-Horse-Battery-9",
            is_staff=staff,
        )
        for name in groups:
            group, _ = Group.objects.get_or_create(name=name)
            user.groups.add(group)
        return user

    def enroll(self, user):
        material = begin_enrollment(user)
        with patch("apps.mini_admin.mfa.time.time", return_value=60):
            codes = confirm_enrollment(
                user,
                totp_code(material["secret"], at_time=60),
            )
        return material["secret"], codes

    def _login_mini_admin(self, user):
        return self.client.post(
            reverse("mini_admin:login"),
            {"identifier": user.username, "password": "Correct-Horse-Battery-9"},
        )

    def test_password_login_enrolls_and_only_authenticates_after_confirmation(self):
        user = self.create_user(groups=(MINI_ADMIN_ACCESS_GROUP,))

        first_factor = self._login_mini_admin(user)

        self.assertEqual(first_factor.status_code, 302)
        self.assertEqual(first_factor.url, reverse("mini_admin:mfa_challenge"))
        self.assertNotIn(MINI_ADMIN_COOKIE_NAME, first_factor.cookies)
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertEqual(set(self.client.session[PENDING_MFA_SESSION_KEY]), {
            "user_id",
            "surface",
            "expires_at",
        })
        setup_page = self.client.get(first_factor.url)
        self.assertEqual(setup_page.status_code, 200)
        self.assertContains(setup_page, "Set up administrative MFA")

        setup = self.client.post(
            reverse("mini_admin:mfa_setup"),
            {"action": "begin"},
        )
        self.assertEqual(setup.status_code, 200)
        self.assertContains(setup, "otpauth://totp/")
        self.assertNotIn(MINI_ADMIN_COOKIE_NAME, setup.cookies)

        device = AdminMFADevice.objects.get(user=user)
        from .mfa import _decrypt_secret

        secret = _decrypt_secret(device)
        with patch("apps.mini_admin.mfa.time.time", return_value=90):
            confirmed = self.client.post(
                reverse("mini_admin:mfa_setup"),
                {
                    "action": "confirm",
                    "code": totp_code(secret, at_time=90),
                },
            )

        self.assertEqual(confirmed.status_code, 200)
        self.assertIn(MINI_ADMIN_COOKIE_NAME, confirmed.cookies)
        self.assertEqual(len(confirmed.context["recovery_codes"]), 10)
        self.assertNotIn(PENDING_MFA_SESSION_KEY, self.client.session)
        dashboard = self.client.get(reverse("mini_admin:dashboard"))
        self.assertEqual(dashboard.status_code, 200, dashboard.url)
        audit_text = " ".join(
            str(event.metadata) for event in MiniAdminAuditLog.objects.all()
        )
        self.assertNotIn(secret, audit_text)
        self.assertTrue(
            all(code not in audit_text for code in confirmed.context["recovery_codes"])
        )

    def test_existing_factor_challenge_rejects_replay_and_accepts_recovery_once(self):
        user = self.create_user(groups=(MINI_ADMIN_ACCESS_GROUP,))
        secret, recovery_codes = self.enroll(user)
        device = AdminMFADevice.objects.get(user=user)
        old_version = device.credential_version

        first_factor = self._login_mini_admin(user)
        self.assertEqual(first_factor.url, reverse("mini_admin:mfa_challenge"))
        self.assertNotIn(MINI_ADMIN_COOKIE_NAME, first_factor.cookies)

        with patch("apps.mini_admin.mfa.time.time", return_value=90):
            failed = self.client.post(
                reverse("mini_admin:mfa_challenge"),
                {"code": "not-a-code"},
            )
        self.assertEqual(failed.status_code, 400)
        self.assertNotIn(MINI_ADMIN_COOKIE_NAME, failed.cookies)

        accepted = self.client.post(
            reverse("mini_admin:mfa_challenge"),
            {"code": recovery_codes[0]},
        )
        self.assertEqual(accepted.status_code, 302)
        self.assertIn(MINI_ADMIN_COOKIE_NAME, accepted.cookies)
        self.assertEqual(
            accepted.cookies[MINI_ADMIN_COOKIE_NAME]["path"],
            MINI_ADMIN_COOKIE_PATH,
        )
        device.refresh_from_db()
        self.assertEqual(device.credential_version, old_version + 1)
        self.assertTrue(
            AdminMFARecoveryCode.objects.filter(
                code_digest=hashlib.sha256(recovery_codes[0].encode("ascii")).hexdigest(),
                consumed_at__isnull=False,
            ).exists()
        )
        self.assertEqual(
            self.client.get(reverse("mini_admin:dashboard")).status_code,
            200,
        )

    def test_mini_admin_cookie_is_invalidated_by_factor_version_change(self):
        user = self.create_user(groups=(MINI_ADMIN_ACCESS_GROUP,))
        secret, _recovery_codes = self.enroll(user)
        first_factor = self._login_mini_admin(user)
        with patch("apps.mini_admin.mfa.time.time", return_value=90):
            response = self.client.post(
                reverse("mini_admin:mfa_challenge"),
                {"code": totp_code(secret, at_time=90)},
            )
        self.assertEqual(first_factor.status_code, 302)
        self.assertIn(MINI_ADMIN_COOKIE_NAME, response.cookies)

        device = AdminMFADevice.objects.get(user=user)
        device.credential_version += 1
        device.save(update_fields=["credential_version", "updated_at"])

        denied = self.client.get(reverse("mini_admin:dashboard"))
        self.assertEqual(denied.status_code, 302)
        self.assertTrue(denied.url.startswith(reverse("mini_admin:login")))

    def test_django_admin_requires_factor_before_creating_session_and_invalidates_old_session(self):
        user = self.create_user(staff=True)
        login = self.client.post(
            reverse("admin:login"),
            {"username": user.username, "password": "Correct-Horse-Battery-9"},
        )

        self.assertEqual(login.status_code, 302)
        self.assertEqual(login.url, reverse("django_admin_mfa_challenge"))
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertNotIn(MFA_SESSION_VERSION_KEY, self.client.session)
        setup_page = self.client.get(login.url)
        self.assertEqual(setup_page.status_code, 200)
        self.assertContains(setup_page, "Set up administrative MFA")

        self.client.post(reverse("django_admin_mfa_setup"), {"action": "begin"})
        device = AdminMFADevice.objects.get(user=user)
        from .mfa import _decrypt_secret

        secret = _decrypt_secret(device)
        with patch("apps.mini_admin.mfa.time.time", return_value=60):
            completed = self.client.post(
                reverse("django_admin_mfa_setup"),
                {"action": "confirm", "code": totp_code(secret, at_time=60)},
            )

        self.assertEqual(completed.status_code, 200)
        self.assertIn("_auth_user_id", self.client.session)
        device.refresh_from_db()
        self.assertEqual(
            self.client.session[MFA_SESSION_VERSION_KEY],
            device.credential_version,
        )
        session_key = self.client.session.session_key
        protected = self.client.get(reverse("admin:index"))
        self.assertEqual(protected.status_code, 200, protected.url)

        device.refresh_from_db()
        device.credential_version += 1
        device.save(update_fields=["credential_version", "updated_at"])
        denied = self.client.get(reverse("admin:index"))

        self.assertEqual(denied.status_code, 302)
        self.assertEqual(denied.url, reverse("django_admin_mfa_login"))
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertNotEqual(session_key, self.client.session.session_key)