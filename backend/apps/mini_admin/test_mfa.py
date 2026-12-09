import base64
import hashlib
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import RequestFactory, TestCase, override_settings

from .constants import MINI_ADMIN_MANAGER_GROUP
from .mfa import (
    MFAConfigurationError,
    _decrypt_secret,
    begin_enrollment,
    begin_pre_auth_challenge,
    confirm_enrollment,
    consume_recovery_code,
    get_pre_auth_challenge,
    PENDING_MFA_SESSION_KEY,
    reset_or_disable,
    totp_code,
    verify_login_challenge,
)
from .models import AdminMFADevice, AdminMFARecoveryCode, MiniAdminAuditLog
from .ratelimit import clear_mfa_failures, is_mfa_locked, register_mfa_failure

User = get_user_model()
TEST_KEY = base64.urlsafe_b64encode(b"m" * 32).decode("ascii").rstrip("=")


@override_settings(
    MINI_ADMIN_MFA_ENCRYPTION_KEY=TEST_KEY,
    MINI_ADMIN_MFA_RECOVERY_CODE_COUNT=8,
    CACHES={
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "mini-admin-mfa-tests",
        }
    },
)
class AdminMFAServicesTests(TestCase):
    def setUp(self):
        from django.core.cache import cache

        cache.clear()
        self.user = User.objects.create_user(
            username="mfa-user",
            email="mfa-user@example.test",
            password="Strong-test-password-123",
        )
        self.request = RequestFactory().post("/mfa/", REMOTE_ADDR="192.0.2.10")

    def enroll(self):
        material = begin_enrollment(self.user, request=self.request)
        with patch("apps.mini_admin.mfa.time.time", return_value=90):
            recovery_codes = confirm_enrollment(
                self.user,
                totp_code(material["secret"], at_time=90),
                request=self.request,
            )
        return material, recovery_codes

    def test_totp_matches_rfc_6238_sha1_vectors(self):
        secret = base64.b32encode(b"12345678901234567890").decode("ascii").rstrip("=")

        self.assertEqual(totp_code(secret, at_time=59), "287082")
        self.assertEqual(totp_code(secret, at_time=1111111109), "081804")
        self.assertEqual(totp_code(secret, at_time=2000000000), "279037")

    @override_settings(MINI_ADMIN_MFA_CHALLENGE_SECONDS=60)
    def test_pre_auth_session_contains_only_short_lived_non_authorizing_state(self):
        self.request.session = {"_auth_user_id": "stale-authenticated-session"}
        expires_at = begin_pre_auth_challenge(
            self.request,
            self.user,
            "mini_admin",
        )

        state = self.request.session[PENDING_MFA_SESSION_KEY]
        self.assertEqual(set(state), {"user_id", "surface", "expires_at"})
        self.assertEqual(state["user_id"], str(self.user.pk))
        self.assertEqual(state["surface"], "mini_admin")
        self.assertEqual(state["expires_at"], expires_at)
        self.assertEqual(set(self.request.session), {PENDING_MFA_SESSION_KEY})
        self.assertNotIn("_auth_user_id", self.request.session)
        self.assertEqual(
            get_pre_auth_challenge(self.request, "mini_admin"),
            self.user,
        )
        self.assertIsNone(get_pre_auth_challenge(self.request, "django_admin"))
        self.assertNotIn(PENDING_MFA_SESSION_KEY, self.request.session)

        begin_pre_auth_challenge(self.request, self.user, "django_admin")
        self.request.session[PENDING_MFA_SESSION_KEY]["expires_at"] = 0
        self.assertIsNone(get_pre_auth_challenge(self.request, "django_admin"))
        self.assertNotIn(PENDING_MFA_SESSION_KEY, self.request.session)

    def test_secret_is_encrypted_and_enrollment_requires_confirmation(self):
        material = begin_enrollment(self.user, request=self.request)
        device = AdminMFADevice.objects.get(user=self.user)

        self.assertEqual(device.state, AdminMFADevice.State.PENDING)
        self.assertNotIn(material["secret"].encode("ascii"), bytes(device.encrypted_secret))
        self.assertEqual(_decrypt_secret(device), material["secret"])
        self.assertIn("otpauth://totp/", material["provisioning_uri"])
        self.assertIsNone(
            confirm_enrollment(self.user, "not-a-code", request=self.request)
        )
        device.refresh_from_db()
        self.assertEqual(device.state, AdminMFADevice.State.PENDING)
        self.assertFalse(device.recovery_codes.exists())

        with patch("apps.mini_admin.mfa.time.time", return_value=90):
            recovery_codes = confirm_enrollment(
                self.user,
                totp_code(material["secret"], at_time=90),
                request=self.request,
            )

        self.assertEqual(len(recovery_codes), 8)
        self.assertTrue(all(len(code) == 32 for code in recovery_codes))
        self.assertEqual(AdminMFARecoveryCode.objects.count(), 8)
        stored_digests = set(
            AdminMFARecoveryCode.objects.values_list("code_digest", flat=True)
        )
        self.assertTrue(
            all(
                hashlib.sha256(code.encode("ascii")).hexdigest()
                in stored_digests
                for code in recovery_codes
            )
        )
        audit_text = " ".join(str(event.metadata) for event in MiniAdminAuditLog.objects.all())
        self.assertNotIn(material["secret"], audit_text)
        self.assertTrue(all(code not in audit_text for code in recovery_codes))

    def test_totp_replay_and_recovery_code_reuse_are_rejected(self):
        material, recovery_codes = self.enroll()
        device = AdminMFADevice.objects.get(user=self.user)
        confirmed_version = device.credential_version
        initial_recovery_digest = AdminMFARecoveryCode.objects.first().code_digest

        with patch("apps.mini_admin.mfa.time.time", return_value=90):
            self.assertFalse(
                verify_login_challenge(
                    self.user,
                    totp_code(material["secret"], at_time=90),
                    request=self.request,
                )
            )
        with patch("apps.mini_admin.mfa.time.time", return_value=120):
            next_code = totp_code(material["secret"], at_time=120)
            self.assertTrue(
                verify_login_challenge(self.user, next_code, request=self.request)
            )
            self.assertFalse(
                verify_login_challenge(self.user, next_code, request=self.request)
            )

        self.assertTrue(
            consume_recovery_code(
                self.user,
                recovery_codes[0],
                request=self.request,
            )
        )
        self.assertFalse(
            consume_recovery_code(
                self.user,
                recovery_codes[0],
                request=self.request,
            )
        )
        device.refresh_from_db()
        self.assertEqual(device.credential_version, confirmed_version + 1)
        self.assertTrue(
            AdminMFARecoveryCode.objects.filter(
                code_digest=initial_recovery_digest,
                consumed_at__isnull=False,
            ).exists()
        )

    def test_audit_failure_rolls_back_enrollment_confirmation(self):
        material = begin_enrollment(self.user, request=self.request)
        with patch(
            "apps.mini_admin.mfa.record_mini_admin_event",
            side_effect=RuntimeError("audit unavailable"),
        ):
            with patch("apps.mini_admin.mfa.time.time", return_value=90):
                with self.assertRaisesRegex(RuntimeError, "audit unavailable"):
                    confirm_enrollment(
                        self.user,
                        totp_code(material["secret"], at_time=90),
                        request=self.request,
                    )

        device = AdminMFADevice.objects.get(user=self.user)
        self.assertEqual(device.state, AdminMFADevice.State.PENDING)
        self.assertIsNone(device.confirmed_at)
        self.assertFalse(device.recovery_codes.exists())

    def test_tampered_encrypted_seed_fails_closed(self):
        self.enroll()
        device = AdminMFADevice.objects.get(user=self.user)
        encrypted = bytes(device.encrypted_secret)
        device.encrypted_secret = encrypted[:-1] + bytes([encrypted[-1] ^ 1])
        device.save(update_fields=["encrypted_secret"])

        with self.assertRaises(MFAConfigurationError):
            verify_login_challenge(self.user, "000000", request=self.request)

    def test_recovery_and_reset_audit_failures_roll_back_credential_changes(self):
        _, recovery_codes = self.enroll()
        device = AdminMFADevice.objects.get(user=self.user)
        prior_version = device.credential_version
        recovery = AdminMFARecoveryCode.objects.get(
            code_digest=hashlib.sha256(recovery_codes[0].encode("ascii")).hexdigest()
        )
        manager = User.objects.create_user(username="rollback-manager")
        manager_group, _ = Group.objects.get_or_create(name=MINI_ADMIN_MANAGER_GROUP)
        manager.groups.add(manager_group)

        with patch(
            "apps.mini_admin.mfa.record_mini_admin_event",
            side_effect=RuntimeError("audit unavailable"),
        ):
            with self.assertRaisesRegex(RuntimeError, "audit unavailable"):
                consume_recovery_code(
                    self.user,
                    recovery_codes[0],
                    request=self.request,
                )

        recovery.refresh_from_db()
        device.refresh_from_db()
        self.assertIsNone(recovery.consumed_at)
        self.assertEqual(device.credential_version, prior_version)

        with patch(
            "apps.mini_admin.mfa.record_mini_admin_event",
            side_effect=RuntimeError("audit unavailable"),
        ):
            with self.assertRaisesRegex(RuntimeError, "audit unavailable"):
                reset_or_disable(
                    user=self.user,
                    actor=manager,
                    reason="suspected_compromise",
                    request=self.request,
                )

        device.refresh_from_db()
        recovery.refresh_from_db()
        self.assertEqual(device.state, AdminMFADevice.State.CONFIRMED)
        self.assertEqual(device.credential_version, prior_version)
        self.assertIsNone(recovery.consumed_at)

    def test_reset_increments_credential_version_deletes_recovery_and_audits(self):
        _, recovery_codes = self.enroll()
        device = AdminMFADevice.objects.get(user=self.user)
        prior_version = device.credential_version
        manager = User.objects.create_user(username="mfa-manager")
        manager_group, _ = Group.objects.get_or_create(name=MINI_ADMIN_MANAGER_GROUP)
        manager.groups.add(manager_group)

        reset_or_disable(
            user=self.user,
            actor=manager,
            reason="lost_device",
            request=self.request,
        )

        device.refresh_from_db()
        self.assertEqual(device.state, AdminMFADevice.State.DISABLED)
        self.assertEqual(device.credential_version, prior_version + 1)
        self.assertEqual(bytes(device.encrypted_secret), b"")
        self.assertFalse(device.recovery_codes.exists())
        event = MiniAdminAuditLog.objects.get(event_type="admin_mfa_reset")
        self.assertEqual(event.metadata["reason"], "lost_device")
        self.assertTrue(all(code not in str(event.metadata) for code in recovery_codes))

    def test_reset_requires_manager_authority_and_a_reason(self):
        user = User.objects.create_user(username="not-a-manager")
        with self.assertRaises(PermissionDenied):
            reset_or_disable(
                user=self.user,
                actor=user,
                reason="Support request",
                request=self.request,
            )

        manager = User.objects.create_user(username="mfa-manager")
        manager_group, _ = Group.objects.get_or_create(name=MINI_ADMIN_MANAGER_GROUP)
        manager.groups.add(manager_group)
        with self.assertRaises(ValidationError):
            reset_or_disable(
                user=self.user,
                actor=manager,
                reason="",
                request=self.request,
            )

    def test_mfa_encryption_fails_closed_when_key_is_missing_or_invalid(self):
        with override_settings(MINI_ADMIN_MFA_ENCRYPTION_KEY=""):
            with self.assertRaises(MFAConfigurationError):
                begin_enrollment(self.user, request=self.request)
        with override_settings(MINI_ADMIN_MFA_ENCRYPTION_KEY="not-a-valid-key"):
            with self.assertRaises(MFAConfigurationError):
                begin_enrollment(self.user, request=self.request)
        self.assertFalse(AdminMFADevice.objects.filter(user=self.user).exists())

    @override_settings(MINI_ADMIN_MFA_MAX_ATTEMPTS=3)
    def test_mfa_failures_throttle_per_user_and_ip_and_clear_after_success(self):
        self.assertFalse(is_mfa_locked(self.request, self.user, "mini_admin"))
        for _ in range(3):
            register_mfa_failure(self.request, self.user, "mini_admin")
        self.assertTrue(is_mfa_locked(self.request, self.user, "mini_admin"))

        clear_mfa_failures(self.request, self.user, "mini_admin")

        self.assertFalse(is_mfa_locked(self.request, self.user, "mini_admin"))