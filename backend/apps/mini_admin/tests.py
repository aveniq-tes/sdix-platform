import json
import time
import uuid
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core import serializers, signing
from django.core.management import call_command
from django.http import HttpResponse
from django.test import (
    Client,
    SimpleTestCase,
    TestCase,
    TransactionTestCase,
    override_settings,
)
from django.test.client import RequestFactory
from django.urls import reverse

from config.admin_path import (
    admin_url_path,
    resolve_admin_path,
    validate_admin_paths,
)
from config.mini_admin_config import resolve_google_oauth_config

from .audit import record_mini_admin_event
from .auth import issue_mini_admin_cookie
from .constants import (
    FULL_DJANGO_ADMIN_GROUP,
    MINI_ADMIN_ACCESS_GROUP,
    MINI_ADMIN_COOKIE_NAME,
    MINI_ADMIN_COOKIE_PATH,
    MINI_ADMIN_COOKIE_SALT,
    MINI_ADMIN_MANAGER_GROUP,
)
from .google_oauth import (
    OAUTH_COOKIE_NAME,
    OAUTH_COOKIE_PATH,
    OAuthError,
    resolve_authorized_user,
    validate_id_token,
)
from .models import (
    AdminMFADevice,
    AdminMFARecoveryCode,
    MiniAdminAuditLog,
    MiniAdminIdentity,
)
from .mfa import MFA_SESSION_VERSION_KEY
from .services import apply_mini_admin_user_action

User = get_user_model()

PASSWORD = "Correct-Horse-Battery-9"


def force_login_admin_with_factor(client, user):
    device, _ = AdminMFADevice.objects.update_or_create(
        user=user,
        defaults={
            "encrypted_secret": b"test-encrypted-factor",
            "state": AdminMFADevice.State.CONFIRMED,
            "credential_version": 1,
        },
    )
    client.force_login(user)
    session = client.session
    session[MFA_SESSION_VERSION_KEY] = device.credential_version
    session.save()


class AdminPathConfigTests(SimpleTestCase):
    def test_valid_path_is_returned(self):
        value = "sdix-abcdefghijklmnop"
        self.assertEqual(
            resolve_admin_path(value, debug=False, secret_key="x"), value
        )
        self.assertEqual(admin_url_path(value), f"/{value}/")

    def test_surrounding_slashes_are_stripped(self):
        self.assertEqual(
            resolve_admin_path(
                "/sdix-abcdefghijklmnop/", debug=False, secret_key="x"
            ),
            "sdix-abcdefghijklmnop",
        )

    def test_empty_path_derives_stable_debug_path(self):
        first = resolve_admin_path("", debug=True, secret_key="stable-key")
        second = resolve_admin_path("", debug=True, secret_key="stable-key")
        self.assertEqual(first, second)
        self.assertTrue(first.startswith("dev-admin-"))

    def test_development_admin_paths_are_independent(self):
        django_path = resolve_admin_path(
            "", debug=True, secret_key="same-key"
        )
        mini_path = resolve_admin_path(
            "",
            debug=True,
            secret_key="same-key:mini-admin",
            setting_name="MINI_ADMIN_PATH",
            development_prefix="dev-mini-admin",
        )
        self.assertNotEqual(django_path, mini_path)
        self.assertTrue(mini_path.startswith("dev-mini-admin-"))

    def test_previous_path_can_be_empty(self):
        self.assertEqual(
            resolve_admin_path(
                "",
                debug=False,
                secret_key="x",
                setting_name="MINI_ADMIN_PREVIOUS_PATH",
                allow_empty=True,
            ),
            "",
        )

    def test_duplicate_admin_paths_are_rejected_without_echoing_them(self):
        secret_path = "sdix-abcdefghijklmnop"
        with self.assertRaisesRegex(
            ImproperlyConfigured, "must be unique"
        ) as ctx:
            validate_admin_paths(secret_path, "sdix-otherabcdefghijkl", secret_path)
        self.assertNotIn(secret_path, str(ctx.exception))

    def test_empty_path_rejected_outside_debug(self):
        with self.assertRaises(ImproperlyConfigured):
            resolve_admin_path("", debug=False, secret_key="x")

    def test_reserved_path_rejected(self):
        with self.assertRaises(ImproperlyConfigured):
            resolve_admin_path("mini-admin", debug=False, secret_key="x")

    def test_legacy_path_is_allowed_only_as_an_explicit_rotation_alias(self):
        self.assertEqual(
            resolve_admin_path(
                "mini-admin",
                debug=False,
                secret_key="x",
                setting_name="MINI_ADMIN_PREVIOUS_PATH",
                allow_legacy_alias=True,
            ),
            "mini-admin",
        )

    def test_mini_admin_path_generator_emits_a_valid_random_path(self):
        from io import StringIO

        output = StringIO()
        call_command("generate_mini_admin_path", stdout=output)
        generated = output.getvalue().strip()

        self.assertTrue(generated.startswith("sdix-mini-"))
        self.assertEqual(
            resolve_admin_path(generated, debug=False, secret_key="x"), generated
        )

    def test_short_path_rejected(self):
        with self.assertRaises(ImproperlyConfigured):
            resolve_admin_path("tooshort", debug=False, secret_key="x")

    def test_unsafe_characters_rejected(self):
        for value in (
            "sdix-abc defghijklmnop",
            "sdix-abc/defghijklmnop",
            "sdix-abc?defghijklmnop",
            "sdix-..abcdefghijklmn",
            "-sdix-abcdefghijklmnop",
        ):
            with self.subTest(value=value):
                with self.assertRaises(ImproperlyConfigured):
                    resolve_admin_path(value, debug=False, secret_key="x")


class AdminUrlTests(TestCase):
    def test_default_admin_prefix_is_gone(self):
        self.assertEqual(self.client.get("/admin/").status_code, 404)
        self.assertEqual(self.client.get("/admin/login/").status_code, 404)

    def test_default_mini_admin_prefix_is_gone(self):
        self.assertEqual(self.client.get("/mini-admin/").status_code, 404)

    def test_mini_admin_is_mounted_at_its_configured_path(self):
        self.assertEqual(
            reverse("mini_admin:dashboard"), f"/{settings.MINI_ADMIN_PATH}/"
        )
        response = self.client.get(reverse("mini_admin:dashboard"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("mini_admin:login"), response.url)

    def test_admin_is_mounted_at_configured_path(self):
        self.assertEqual(
            reverse("admin:index"), f"/{settings.DJANGO_ADMIN_PATH}/"
        )
        response = self.client.get(reverse("admin:index"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("admin:login"), response.url)

    def test_analytics_routes_follow_configured_admin_paths(self):
        self.assertTrue(
            reverse("mini_admin:analytics")
            == f"/{settings.MINI_ADMIN_PATH}/analytics/",
            "Mini Admin analytics must use MINI_ADMIN_PATH.",
        )
        self.assertTrue(
            reverse("admin_analytics")
            == f"/{settings.DJANGO_ADMIN_PATH}/analytics/",
            "Django Admin analytics must use DJANGO_ADMIN_PATH.",
        )

    def test_admin_login_page_loads_at_custom_path(self):
        response = self.client.get(reverse("admin:login"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "unfold/css/styles.css")
        self.assertContains(response, "sdix_admin/admin-animations.css")
        self.assertContains(response, "SDIX")

    def test_unfold_theme_does_not_bypass_admin_permissions(self):
        user = User.objects.create_user(
            username="theme-staff",
            password=PASSWORD,
            is_staff=True,
        )
        changelist_url = reverse("admin:organizations_organization_changelist")
        force_login_admin_with_factor(self.client, user)
        self.assertEqual(self.client.get(reverse("admin:index")).status_code, 200)
        self.assertEqual(self.client.get(changelist_url).status_code, 403)

        user.user_permissions.add(
            Permission.objects.get(codename="view_organization")
        )
        response = self.client.get(changelist_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "unfold")


class DjangoAdminSecurityTests(TestCase):
    def setUp(self):
        cache.clear()

    @override_settings(
        DJANGO_ADMIN_LOGIN_MAX_ATTEMPTS=2,
        DJANGO_ADMIN_LOGIN_LOCKOUT_SECONDS=60,
    )
    def test_repeated_invalid_logins_are_throttled(self):
        login_url = reverse("admin:login")
        for _ in range(2):
            self.assertEqual(
                self.client.post(
                    login_url, {"username": "unknown", "password": "wrong"}
                ).status_code,
                200,
            )

        response = self.client.post(
            login_url, {"username": "unknown", "password": "wrong"}
        )
        self.assertEqual(response.status_code, 429)
        self.assertNotIn(settings.DJANGO_ADMIN_PATH, response.content.decode())

    @override_settings(DJANGO_ADMIN_SESSION_IDLE_SECONDS=10)
    def test_idle_admin_session_is_logged_out(self):
        staff = User.objects.create_user(
            username="idle-staff",
            password=PASSWORD,
            is_staff=True,
            is_superuser=True,
        )
        force_login_admin_with_factor(self.client, staff)
        session = self.client.session
        session["_sdix_admin_session_started_at"] = int(time.time()) - 20
        session["_sdix_admin_session_last_activity"] = int(time.time()) - 11
        session.save()

        response = self.client.get(reverse("admin:index"))
        self.assertRedirects(
            response, reverse("admin:login"), fetch_redirect_response=False
        )
        self.assertNotIn("_auth_user_id", self.client.session)

    @override_settings(DJANGO_ADMIN_SESSION_ABSOLUTE_SECONDS=10)
    def test_absolute_admin_session_expiration_is_enforced(self):
        staff = User.objects.create_user(
            username="absolute-staff",
            password=PASSWORD,
            is_staff=True,
            is_superuser=True,
        )
        force_login_admin_with_factor(self.client, staff)
        session = self.client.session
        session["_sdix_admin_session_started_at"] = int(time.time()) - 11
        session["_sdix_admin_session_last_activity"] = int(time.time())
        session.save()

        response = self.client.get(reverse("admin:index"))
        self.assertEqual(response.status_code, 302)
        self.assertNotIn("_auth_user_id", self.client.session)


class GoogleOAuthConfigTests(SimpleTestCase):
    def _resolve(self, **overrides):
        params = {
            "debug": True,
            "mini_admin_path": settings.MINI_ADMIN_PATH,
            "client_id": "client-id",
            "client_secret": "client-secret",
            "redirect_uri": (
                f"http://localhost:8000/{settings.MINI_ADMIN_PATH}/"
                "auth/google/callback/"
            ),
            "enabled_raw": "",
            "allowed_domains_raw": "",
            "timeout_raw": "10",
            "state_seconds_raw": "600",
        }
        params.update(overrides)
        return resolve_google_oauth_config(**params)

    def test_credentials_enable_oauth(self):
        config = self._resolve()
        self.assertTrue(config["enabled"])

    def test_partial_credentials_are_rejected(self):
        with self.assertRaises(ImproperlyConfigured):
            self._resolve(client_secret="")

    def test_enabled_without_credentials_is_rejected(self):
        with self.assertRaises(ImproperlyConfigured):
            self._resolve(client_id="", client_secret="", enabled_raw="true")

    def test_enabled_without_redirect_uri_is_rejected(self):
        with self.assertRaises(ImproperlyConfigured):
            self._resolve(redirect_uri="")

    def test_redirect_uri_must_match_callback_path(self):
        with self.assertRaises(ImproperlyConfigured):
            self._resolve(
                redirect_uri="https://app.example.com/oauth/callback/"
            )

    def test_https_required_outside_debug(self):
        with self.assertRaises(ImproperlyConfigured):
            self._resolve(
                debug=False,
                redirect_uri=(
                    f"http://app.example.com/{settings.MINI_ADMIN_PATH}/"
                    "auth/google/callback/"
                ),
            )

    def test_allowed_domains_are_normalized(self):
        config = self._resolve(
            allowed_domains_raw="Example.com, example.org,example.com"
        )
        self.assertEqual(config["allowed_domains"], ("example.com", "example.org"))

    def test_invalid_domain_is_rejected(self):
        with self.assertRaises(ImproperlyConfigured):
            self._resolve(allowed_domains_raw="not a domain")

    def test_non_positive_timeout_is_rejected(self):
        with self.assertRaises(ImproperlyConfigured):
            self._resolve(timeout_raw="0")


@override_settings(
    MINI_ADMIN_COOKIE_SECURE=False,
    CACHES={
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "mini-admin-tests",
        }
    },
)
class MiniAdminTestCase(TestCase):
    def setUp(self):
        cache.clear()

    def make_user(self, username="alice", *, groups=(MINI_ADMIN_ACCESS_GROUP,), **kwargs):
        email = kwargs.pop("email", f"{username}@example.com")
        user = User.objects.create_user(
            username=username, email=email, password=PASSWORD, **kwargs
        )
        for name in groups:
            user.groups.add(Group.objects.get(name=name))
        return user

    def _test_mfa_credential_version(self, user):
        device, _ = AdminMFADevice.objects.update_or_create(
            user=user,
            defaults={
                "encrypted_secret": b"test-encrypted-factor",
                "state": AdminMFADevice.State.CONFIRMED,
                "credential_version": 1,
            },
        )
        return device.credential_version

    def authenticate_mini_admin(self, user):
        response = HttpResponse()
        issue_mini_admin_cookie(
            response,
            user,
            credential_version=self._test_mfa_credential_version(user),
        )
        self.client.cookies[MINI_ADMIN_COOKIE_NAME] = response.cookies[
            MINI_ADMIN_COOKIE_NAME
        ].value

    def get_csrf_token(self, url):
        self.client.get(url)
        return self.client.cookies["csrftoken"].value


class LoginTests(MiniAdminTestCase):
    def test_login_page_renders(self):
        response = self.client.get(reverse("mini_admin:login"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Sign in")

    def test_valid_password_and_group_logs_in(self):
        user = self.make_user()
        response = self.client.post(
            reverse("mini_admin:login"),
            {"identifier": "alice", "password": PASSWORD},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse("mini_admin:mfa_challenge"))
        self.assertNotIn(MINI_ADMIN_COOKIE_NAME, response.cookies)
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertIn("sdix_admin_mfa_pending", self.client.session)
        setup_response = self.client.get(response.url)
        self.assertEqual(setup_response.status_code, 200)
        self.assertContains(setup_response, "Set up administrative MFA")
        self.assertEqual(self.client.get(reverse("mini_admin:dashboard")).status_code, 302)
        self.assertTrue(
            MiniAdminAuditLog.objects.filter(
                event_type="login_primary_success", actor=user
            ).exists()
        )

    def test_login_with_unique_email(self):
        self.make_user(email="unique@example.com")
        response = self.client.post(
            reverse("mini_admin:login"),
            {"identifier": "unique@example.com", "password": PASSWORD},
        )
        self.assertEqual(response.status_code, 302)

    def test_user_without_group_is_denied(self):
        user = self.make_user(groups=())
        response = self.client.post(
            reverse("mini_admin:login"),
            {"identifier": "alice", "password": PASSWORD},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Invalid username or password")
        self.assertNotIn(MINI_ADMIN_COOKIE_NAME, response.cookies)
        self.assertTrue(
            MiniAdminAuditLog.objects.filter(
                event_type="login_denied", actor=user
            ).exists()
        )

    def test_wrong_password_is_generic(self):
        self.make_user()
        response = self.client.post(
            reverse("mini_admin:login"),
            {"identifier": "alice", "password": "wrong-password"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Invalid username or password")
        self.assertNotIn(MINI_ADMIN_COOKIE_NAME, response.cookies)
        self.assertTrue(
            MiniAdminAuditLog.objects.filter(event_type="login_failed").exists()
        )

    @override_settings(MINI_ADMIN_LOGIN_MAX_ATTEMPTS=2)
    def test_lockout_after_repeated_failures(self):
        self.make_user()
        for _ in range(2):
            self.client.post(
                reverse("mini_admin:login"),
                {"identifier": "alice", "password": "wrong-password"},
            )
        response = self.client.post(
            reverse("mini_admin:login"),
            {"identifier": "alice", "password": PASSWORD},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Too many failed attempts")
        self.assertNotIn(MINI_ADMIN_COOKIE_NAME, response.cookies)
        self.assertTrue(
            MiniAdminAuditLog.objects.filter(event_type="login_locked").exists()
        )

    def test_already_signed_in_redirects(self):
        self.authenticate_mini_admin(self.make_user())
        response = self.client.get(reverse("mini_admin:login"))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse("mini_admin:dashboard"))

    def test_mini_admin_login_does_not_create_django_session(self):
        self.make_user()
        self.client.post(
            reverse("mini_admin:login"),
            {"identifier": "alice", "password": PASSWORD},
        )
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertEqual(
            self.client.get(reverse("admin:index")).status_code, 302
        )

    def test_django_login_does_not_authenticate_mini_admin(self):
        staff = User.objects.create_user(
            username="staff",
            email="staff@example.com",
            password=PASSWORD,
            is_staff=True,
        )
        self.client.force_login(staff)
        response = self.client.get(reverse("mini_admin:dashboard"))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.url.startswith(reverse("mini_admin:login")))

    def test_logout_requires_post_and_clears_cookie(self):
        self.authenticate_mini_admin(self.make_user())
        self.assertEqual(
            self.client.get(reverse("mini_admin:logout")).status_code, 405
        )
        response = self.client.post(reverse("mini_admin:logout"))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response.cookies[MINI_ADMIN_COOKIE_NAME]["max-age"], 0
        )
        self.assertEqual(
            self.client.get(reverse("mini_admin:dashboard")).status_code, 302
        )


class CookieSecurityTests(MiniAdminTestCase):
    def test_cookie_flags(self):
        response = HttpResponse()
        issue_mini_admin_cookie(
            response,
            self.make_user(),
            credential_version=1,
        )
        cookie = response.cookies[MINI_ADMIN_COOKIE_NAME]
        self.assertTrue(cookie["httponly"])
        self.assertEqual(cookie["samesite"], "Lax")
        self.assertEqual(cookie["path"], MINI_ADMIN_COOKIE_PATH)

    def test_tampered_cookie_is_rejected(self):
        self.client.cookies[MINI_ADMIN_COOKIE_NAME] = "tampered-value"
        response = self.client.get(reverse("mini_admin:dashboard"))
        self.assertEqual(response.status_code, 302)

    @override_settings(MINI_ADMIN_SESSION_IDLE_SECONDS=60)
    def test_idle_timeout(self):
        import time as time_module

        self.authenticate_mini_admin(self.make_user())
        future = int(time_module.time()) + 120
        with patch("apps.mini_admin.auth.time.time", return_value=future):
            response = self.client.get(reverse("mini_admin:dashboard"))
        self.assertEqual(response.status_code, 302)

    @override_settings(
        MINI_ADMIN_SESSION_ABSOLUTE_SECONDS=100,
        MINI_ADMIN_SESSION_IDLE_SECONDS=500,
    )
    def test_activity_refresh_preserves_absolute_session_start(self):
        user = self.make_user()
        issued_at = 1_700_000_000
        with patch("apps.mini_admin.auth.time.time", return_value=issued_at):
            self.authenticate_mini_admin(user)
            login = self.client.get(reverse("mini_admin:dashboard"))

        original_payload = signing.loads(
            self.client.cookies[MINI_ADMIN_COOKIE_NAME].value,
            salt=MINI_ADMIN_COOKIE_SALT,
        )
        self.assertEqual(original_payload["iat"], issued_at)

        with patch("apps.mini_admin.auth.time.time", return_value=issued_at + 60):
            active_response = self.client.get(reverse("mini_admin:dashboard"))
        refreshed_payload = signing.loads(
            active_response.cookies[MINI_ADMIN_COOKIE_NAME].value,
            salt=MINI_ADMIN_COOKIE_SALT,
        )
        self.assertEqual(refreshed_payload["iat"], issued_at)
        self.assertEqual(refreshed_payload["last"], issued_at + 60)
        self.assertEqual(
            int(active_response.cookies[MINI_ADMIN_COOKIE_NAME]["max-age"]), 40
        )

        with patch("apps.mini_admin.auth.time.time", return_value=issued_at + 101):
            expired_response = self.client.get(reverse("mini_admin:dashboard"))
        self.assertEqual(expired_response.status_code, 302)

    def test_password_change_invalidates_cookie(self):
        user = self.make_user()
        self.authenticate_mini_admin(user)
        user.set_password("Another-Strong-Password-9")
        user.save()
        response = self.client.get(reverse("mini_admin:dashboard"))
        self.assertEqual(response.status_code, 302)

    def test_group_removal_invalidates_cookie(self):
        user = self.make_user()
        self.authenticate_mini_admin(user)
        user.groups.clear()
        response = self.client.get(reverse("mini_admin:dashboard"))
        self.assertEqual(response.status_code, 302)

    def test_deactivation_invalidates_cookie(self):
        user = self.make_user()
        self.authenticate_mini_admin(user)
        user.is_active = False
        user.save(update_fields=["is_active"])
        response = self.client.get(reverse("mini_admin:dashboard"))
        self.assertEqual(response.status_code, 302)


class PageTests(MiniAdminTestCase):
    def test_dashboard_requires_access(self):
        response = self.client.get(reverse("mini_admin:dashboard"))
        self.assertEqual(response.status_code, 302)

    def test_authorized_pages_render(self):
        self.authenticate_mini_admin(self.make_user())
        for name in (
            "mini_admin:dashboard",
            "mini_admin:users",
            "mini_admin:organizations",
            "mini_admin:activity",
            "mini_admin:settings",
        ):
            with self.subTest(name=name):
                self.assertEqual(
                    self.client.get(reverse(name)).status_code, 200
                )

    def test_user_search_filters_results(self):
        self.authenticate_mini_admin(self.make_user())
        bob = self.make_user("bob", groups=())
        response = self.client.get(reverse("mini_admin:users"), {"q": "bob"})
        self.assertContains(response, "bob")
        self.assertEqual(
            [user.pk for user in response.context["page"].object_list],
            [bob.pk],
        )

    def test_user_detail_and_missing_user(self):
        self.authenticate_mini_admin(self.make_user())
        bob = self.make_user("bob", groups=())
        self.assertEqual(
            self.client.get(
                reverse("mini_admin:user_detail", args=[bob.pk])
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.get(
                reverse("mini_admin:user_detail", args=[999999])
            ).status_code,
            404,
        )

    def test_staff_user_sees_full_admin_link(self):
        staff = self.make_user("staff", is_staff=True)
        self.authenticate_mini_admin(staff)
        response = self.client.get(reverse("mini_admin:dashboard"))
        self.assertContains(response, "Open Full Django Admin")
        self.assertContains(response, f'href="{reverse("admin:index")}"')

    def test_non_staff_user_does_not_see_full_admin_link(self):
        self.authenticate_mini_admin(self.make_user())
        response = self.client.get(reverse("mini_admin:dashboard"))
        self.assertNotContains(response, "Open Full Django Admin")


class PopulatedPageTests(MiniAdminTestCase):
    def test_organization_pages_render_populated_data(self):
        from apps.datasets.models import Dataset
        from apps.organizations.models import Membership, Organization
        from apps.projects.models import ResearchProject

        user = self.make_user()
        self.authenticate_mini_admin(user)
        organization = Organization.objects.create(name="Research Org", slug="research-org")
        Membership.objects.create(
            organization=organization,
            user=user,
            role=Membership.Role.OWNER,
        )
        Dataset.objects.create(
            organization=organization,
            name="Sample dataset",
            created_by=user,
        )
        ResearchProject.objects.create(
            organization=organization,
            title="Sample project",
            created_by=user,
        )

        listing = self.client.get(reverse("mini_admin:organizations"))
        self.assertEqual(listing.status_code, 200)
        self.assertContains(listing, "Research Org")

        detail = self.client.get(
            reverse("mini_admin:organization_detail", args=[organization.pk])
        )
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, "Research projects")
        self.assertContains(detail, "Owner")

    def test_dashboard_and_activity_render_audit_data(self):
        user = self.make_user()
        self.authenticate_mini_admin(user)
        record_mini_admin_event(
            event_type="test_visible_event",
            actor=user,
            target=user,
            target_type="user",
        )

        dashboard = self.client.get(reverse("mini_admin:dashboard"))
        self.assertEqual(dashboard.status_code, 200)
        self.assertContains(dashboard, "test_visible_event")

        activity = self.client.get(reverse("mini_admin:activity"))
        self.assertEqual(activity.status_code, 200)
        self.assertContains(activity, "test_visible_event")


class ManagerActionTests(MiniAdminTestCase):
    def setUp(self):
        super().setUp()
        self.manager = self.make_user(
            "manager", groups=(MINI_ADMIN_MANAGER_GROUP,)
        )
        self.target = self.make_user("target", groups=())

    def test_non_manager_cannot_act(self):
        actor = self.make_user("viewer", groups=(MINI_ADMIN_ACCESS_GROUP,))
        self.authenticate_mini_admin(actor)
        response = self.client.post(
            reverse("mini_admin:user_action", args=[self.target.pk]),
            {"action": "grant_access"},
        )
        self.assertEqual(response.status_code, 403)

    def test_manager_can_grant_and_user_can_then_log_in(self):
        self.authenticate_mini_admin(self.manager)
        response = self.client.post(
            reverse("mini_admin:user_action", args=[self.target.pk]),
            {"action": "grant_access"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            self.target.groups.filter(name=MINI_ADMIN_ACCESS_GROUP).exists()
        )
        self.assertTrue(
            MiniAdminAuditLog.objects.filter(
                event_type="access_granted",
                target_id=str(self.target.pk),
                actor=self.manager,
            ).exists()
        )

        client = Client()
        response = client.post(
            reverse("mini_admin:login"),
            {"identifier": "target", "password": PASSWORD},
        )
        self.assertEqual(response.status_code, 302)

    def test_audit_failure_rolls_back_manager_actions(self):
        before = MiniAdminAuditLog.objects.count()
        for action in ("grant_access", "deactivate"):
            with self.subTest(action=action):
                with patch(
                    "apps.mini_admin.services.record_mini_admin_event",
                    side_effect=RuntimeError("audit unavailable"),
                ):
                    with self.assertRaisesRegex(RuntimeError, "audit unavailable"):
                        apply_mini_admin_user_action(
                            actor=self.manager,
                            target=self.target,
                            action=action,
                        )
                self.target.refresh_from_db()
                self.assertTrue(self.target.is_active)
                self.assertFalse(
                    self.target.groups.filter(
                        name=MINI_ADMIN_ACCESS_GROUP
                    ).exists()
                )
        self.assertEqual(MiniAdminAuditLog.objects.count(), before)

    def test_manager_can_reset_mfa_with_reason_and_audit_the_actor(self):
        device = AdminMFADevice.objects.create(
            user=self.target,
            encrypted_secret=b"encrypted-secret",
            state=AdminMFADevice.State.CONFIRMED,
            credential_version=3,
        )
        recovery = AdminMFARecoveryCode.objects.create(
            device=device,
            code_digest="a" * 64,
        )
        self.authenticate_mini_admin(self.manager)

        missing_reason = self.client.post(
            reverse("mini_admin:user_action", args=[self.target.pk]),
            {"action": "reset_mfa"},
        )
        device.refresh_from_db()
        self.assertEqual(missing_reason.status_code, 400)
        self.assertEqual(device.state, AdminMFADevice.State.CONFIRMED)

        response = self.client.post(
            reverse("mini_admin:user_action", args=[self.target.pk]),
            {
                "action": "reset_mfa",
                "reason": "lost_device",
            },
        )

        device.refresh_from_db()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(device.state, AdminMFADevice.State.DISABLED)
        self.assertEqual(device.credential_version, 4)
        self.assertFalse(AdminMFARecoveryCode.objects.filter(pk=recovery.pk).exists())
        event = MiniAdminAuditLog.objects.get(
            event_type="admin_mfa_reset",
            target_id=str(self.target.pk),
        )
        self.assertEqual(event.actor, self.manager)
        self.assertEqual(event.metadata["reason"], "lost_device")

    def test_management_command_grants_and_audits_groups(self):
        from io import StringIO

        call_command(
            "mini_admin_access",
            self.target.username,
            manager=True,
            stdout=StringIO(),
        )
        self.assertTrue(
            self.target.groups.filter(name=MINI_ADMIN_ACCESS_GROUP).exists()
        )
        self.assertTrue(
            self.target.groups.filter(name=MINI_ADMIN_MANAGER_GROUP).exists()
        )
        self.assertTrue(
            MiniAdminAuditLog.objects.filter(
                event_type="access_groups_granted",
                actor__isnull=True,
                target_id=str(self.target.pk),
                metadata__reason="mini_admin_access_command",
            ).exists()
        )

        call_command(
            "mini_admin_access",
            self.target.username,
            manager=True,
            revoke=True,
            stdout=StringIO(),
        )
        self.assertFalse(
            self.target.groups.filter(name=MINI_ADMIN_ACCESS_GROUP).exists()
        )
        self.assertFalse(
            self.target.groups.filter(name=MINI_ADMIN_MANAGER_GROUP).exists()
        )
        self.assertTrue(
            MiniAdminAuditLog.objects.filter(
                event_type="access_groups_revoked",
                target_id=str(self.target.pk),
            ).exists()
        )

    def test_management_command_audit_failure_rolls_back_group_change(self):
        from io import StringIO

        with patch(
            "apps.mini_admin.services.record_mini_admin_event",
            side_effect=RuntimeError("audit unavailable"),
        ):
            with self.assertRaisesRegex(RuntimeError, "audit unavailable"):
                call_command(
                    "mini_admin_access",
                    self.target.username,
                    stdout=StringIO(),
                )
        self.assertFalse(
            self.target.groups.filter(name=MINI_ADMIN_ACCESS_GROUP).exists()
        )
        self.assertFalse(MiniAdminAuditLog.objects.exists())

    def test_manager_can_deactivate_and_reactivate(self):
        self.authenticate_mini_admin(self.manager)
        self.client.post(
            reverse("mini_admin:user_action", args=[self.target.pk]),
            {"action": "deactivate"},
        )
        self.target.refresh_from_db()
        self.assertFalse(self.target.is_active)

        self.client.post(
            reverse("mini_admin:user_action", args=[self.target.pk]),
            {"action": "activate"},
        )
        self.target.refresh_from_db()
        self.assertTrue(self.target.is_active)

    def test_manager_cannot_modify_self(self):
        self.authenticate_mini_admin(self.manager)
        response = self.client.post(
            reverse("mini_admin:user_action", args=[self.manager.pk]),
            {"action": "deactivate"},
        )
        self.assertEqual(response.status_code, 403)

    def test_manager_cannot_modify_staff_or_other_managers(self):
        staff = self.make_user("staff", groups=(), is_staff=True)
        other_manager = self.make_user(
            "manager2", groups=(MINI_ADMIN_MANAGER_GROUP,)
        )
        self.authenticate_mini_admin(self.manager)
        for target in (staff, other_manager):
            with self.subTest(target=target.username):
                response = self.client.post(
                    reverse("mini_admin:user_action", args=[target.pk]),
                    {"action": "deactivate"},
                )
                self.assertEqual(response.status_code, 403)

    def test_unknown_action_is_rejected(self):
        self.authenticate_mini_admin(self.manager)
        response = self.client.post(
            reverse("mini_admin:user_action", args=[self.target.pk]),
            {"action": "make_superuser"},
        )
        self.assertEqual(response.status_code, 400)

    def test_action_requires_post(self):
        self.authenticate_mini_admin(self.manager)
        response = self.client.get(
            reverse("mini_admin:user_action", args=[self.target.pk])
        )
        self.assertEqual(response.status_code, 405)

    def test_csrf_is_enforced(self):
        client = Client(enforce_csrf_checks=True)
        response = HttpResponse()
        issue_mini_admin_cookie(
            response,
            self.manager,
            credential_version=self._test_mfa_credential_version(self.manager),
        )
        client.cookies[MINI_ADMIN_COOKIE_NAME] = response.cookies[
            MINI_ADMIN_COOKIE_NAME
        ].value
        url = reverse("mini_admin:user_action", args=[self.target.pk])
        self.assertEqual(
            client.get(
                reverse("mini_admin:user_detail", args=[self.target.pk])
            ).status_code,
            200,
        )
        self.assertEqual(
            client.post(url, {"action": "activate"}).status_code, 403
        )
        token = client.cookies["csrftoken"].value
        self.assertEqual(
            client.post(
                url, {"action": "activate"}, HTTP_X_CSRFTOKEN=token
            ).status_code,
            302,
        )


class AuditTests(MiniAdminTestCase):
    def test_audit_rows_are_append_only(self):
        event = record_mini_admin_event(event_type="test_event")
        with self.assertRaises(ValidationError):
            MiniAdminAuditLog.objects.filter(pk=event.pk).update(
                event_type="changed"
            )
        with self.assertRaises(ValidationError):
            MiniAdminAuditLog.objects.filter(pk=event.pk).delete()
        with self.assertRaises(ValidationError):
            event.delete()
        event.refresh_from_db()
        self.assertEqual(event.event_type, "test_event")


class AuditBulkMutationTests(TransactionTestCase):
    def test_audit_bulk_update_is_rejected_without_changing_the_row(self):
        event = record_mini_admin_event(event_type="test_event")
        event.event_type = "changed"

        with self.assertRaises(ValidationError):
            MiniAdminAuditLog.objects.bulk_update([event], ["event_type"])

        self.assertEqual(
            MiniAdminAuditLog.objects.get(pk=event.pk).event_type,
            "test_event",
        )

    def test_unsafe_metadata_is_dropped(self):
        event = record_mini_admin_event(
            event_type="test_event",
            metadata={"reason": "ok", "token": "secret", "authorization": "x"},
        )
        self.assertEqual(event.metadata, {"reason": "ok"})

    def test_invalid_ip_is_not_persisted(self):
        request = RequestFactory().get("/")
        request.META["REMOTE_ADDR"] = "not-an-ip"
        event = record_mini_admin_event(
            event_type="test_event", request=request
        )
        self.assertIsNone(event.ip_address)

    def test_raw_fixture_persistence_is_rejected(self):
        event = record_mini_admin_event(event_type="fixture_source")
        before = MiniAdminAuditLog.objects.count()
        with self.assertRaisesRegex(ValidationError, "Raw fixture persistence"):
            MiniAdminAuditLog(
                event_type="raw_write",
                target_type="user",
                target_id="1",
            ).save_base(raw=True)

        fixture = json.loads(serializers.serialize("json", [event]))
        fixture[0]["pk"] = str(uuid.uuid4())
        deserialized = next(
            serializers.deserialize("json", json.dumps(fixture))
        )
        with self.assertRaisesRegex(ValidationError, "Raw fixture persistence"):
            deserialized.save()
        self.assertEqual(MiniAdminAuditLog.objects.count(), before)


class IdentityModelTests(MiniAdminTestCase):
    def test_identity_string_and_uniqueness(self):
        user = self.make_user()
        MiniAdminIdentity.objects.create(
            user=user, google_subject="subject-1", email="alice@example.com"
        )
        self.assertEqual(
            str(MiniAdminIdentity.objects.get(user=user)),
            f"alice@example.com -> {user.pk}",
        )


GOOGLE_CLIENT_ID = "test-client-id"
GOOGLE_REDIRECT_URI = (
    f"http://localhost:8000/{settings.MINI_ADMIN_PATH}/auth/google/callback/"
)
GOOGLE_SETTINGS = {
    "MINI_ADMIN_GOOGLE_ENABLED": True,
    "GOOGLE_OAUTH_CLIENT_ID": GOOGLE_CLIENT_ID,
    "GOOGLE_OAUTH_CLIENT_SECRET": "test-client-secret",
    "GOOGLE_OAUTH_REDIRECT_URI": GOOGLE_REDIRECT_URI,
    "MINI_ADMIN_GOOGLE_ALLOWED_DOMAINS": (),
}


class FakeResponse:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


def id_token_claims(**overrides):
    now = int(time.time())
    claims = {
        "iss": "https://accounts.google.com",
        "aud": GOOGLE_CLIENT_ID,
        "azp": GOOGLE_CLIENT_ID,
        "exp": str(now + 600),
        "iat": str(now),
        "nonce": "expected-nonce",
        "email_verified": "true",
        "email": "oauth@example.com",
        "sub": "google-subject-1",
    }
    claims.update(overrides)
    return claims


@override_settings(**GOOGLE_SETTINGS)
class OAuthFlowTests(MiniAdminTestCase):
    def _start(self):
        response = self.client.get(reverse("mini_admin:google_start"))
        self.assertEqual(response.status_code, 302)
        params = parse_qs(urlparse(response.url).query)
        self.client.cookies[OAUTH_COOKIE_NAME] = response.cookies[
            OAUTH_COOKIE_NAME
        ].value
        return params

    def test_start_builds_pkce_authorization_request(self):
        params = self._start()
        self.assertEqual(params["client_id"], [GOOGLE_CLIENT_ID])
        self.assertEqual(params["response_type"], ["code"])
        self.assertEqual(params["code_challenge_method"], ["S256"])
        self.assertEqual(params["redirect_uri"], [GOOGLE_REDIRECT_URI])
        self.assertTrue(params["state"][0])
        self.assertTrue(params["nonce"][0])
        self.assertTrue(params["code_challenge"][0])

        cookie = self.client.cookies[OAUTH_COOKIE_NAME]
        self.assertTrue(cookie["httponly"])
        self.assertEqual(cookie["path"], OAUTH_COOKIE_PATH)

    @override_settings(MINI_ADMIN_GOOGLE_ENABLED=False)
    def test_start_disabled_redirects_to_login(self):
        response = self.client.get(reverse("mini_admin:google_start"))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse("mini_admin:login"))

    def test_start_is_rate_limited(self):
        with patch(
            "apps.mini_admin.views.is_oauth_start_limited", return_value=True
        ):
            response = self.client.get(reverse("mini_admin:google_start"))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse("mini_admin:login"))
        self.assertTrue(
            MiniAdminAuditLog.objects.filter(
                event_type="oauth_failed", metadata__reason="rate_limited"
            ).exists()
        )

    def test_callback_success_binds_identity_and_signs_in(self):
        user = self.make_user("oauthuser", email="oauth@example.com")
        params = self._start()
        claims = {
            "sub": "google-subject-1",
            "email": "oauth@example.com",
            "email_domain": "example.com",
        }
        with patch(
            "apps.mini_admin.views.exchange_code",
            return_value={"id_token": "id-token"},
        ), patch(
            "apps.mini_admin.views.validate_id_token", return_value=claims
        ):
            response = self.client.get(
                reverse("mini_admin:google_callback"),
                {"state": params["state"][0], "code": "auth-code"},
            )

        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.url.startswith(reverse("mini_admin:mfa_challenge")))
        self.assertNotIn(MINI_ADMIN_COOKIE_NAME, response.cookies)
        self.assertTrue(
            MiniAdminIdentity.objects.filter(
                user=user, google_subject="google-subject-1"
            ).exists()
        )
        self.assertTrue(
            MiniAdminAuditLog.objects.filter(
                event_type="login_primary_success", actor=user
            ).exists()
        )
        setup_response = self.client.get(response.url)
        self.assertEqual(setup_response.status_code, 200)
        self.assertContains(setup_response, "Set up administrative MFA")
        self.assertEqual(self.client.get(reverse("mini_admin:dashboard")).status_code, 302)

    def test_callback_state_mismatch_is_rejected(self):
        self._start()
        response = self.client.get(
            reverse("mini_admin:google_callback"),
            {"state": "wrong-state", "code": "auth-code"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse("mini_admin:login"))
        self.assertNotIn(MINI_ADMIN_COOKIE_NAME, response.cookies)
        self.assertTrue(
            MiniAdminAuditLog.objects.filter(
                event_type="oauth_failed", metadata__reason="state_mismatch"
            ).exists()
        )

    def test_callback_without_state_cookie_is_rejected(self):
        response = self.client.get(
            reverse("mini_admin:google_callback"),
            {"state": "anything", "code": "auth-code"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            MiniAdminAuditLog.objects.filter(
                event_type="oauth_failed",
                metadata__reason="missing_or_expired_state",
            ).exists()
        )

    def test_callback_provider_error_is_rejected(self):
        self._start()
        response = self.client.get(
            reverse("mini_admin:google_callback"),
            {"error": "access_denied"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            MiniAdminAuditLog.objects.filter(
                event_type="oauth_failed", metadata__reason="access_denied"
            ).exists()
        )

    def test_callback_invalid_id_token_is_rejected(self):
        params = self._start()
        with patch(
            "apps.mini_admin.views.exchange_code",
            return_value={"id_token": "id-token"},
        ), patch(
            "apps.mini_admin.views.validate_id_token",
            side_effect=OAuthError("email_not_verified"),
        ):
            response = self.client.get(
                reverse("mini_admin:google_callback"),
                {"state": params["state"][0], "code": "auth-code"},
            )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            MiniAdminAuditLog.objects.filter(
                event_type="oauth_failed",
                metadata__reason="email_not_verified",
            ).exists()
        )


@override_settings(**GOOGLE_SETTINGS)
class IdTokenValidationTests(SimpleTestCase):
    def _validate(self, claims, nonce="expected-nonce"):
        with patch(
            "apps.mini_admin.google_oauth.requests.get",
            return_value=FakeResponse(200, claims),
        ):
            return validate_id_token("id-token", expected_nonce=nonce)

    def test_valid_token_returns_identity_claims(self):
        result = self._validate(id_token_claims())
        self.assertEqual(result["sub"], "google-subject-1")
        self.assertEqual(result["email"], "oauth@example.com")
        self.assertEqual(result["email_domain"], "example.com")

    def test_invalid_claims_are_rejected(self):
        cases = {
            "wrong_audience": {"aud": "other-client"},
            "wrong_issuer": {"iss": "https://evil.example.com"},
            "expired": {"exp": str(int(time.time()) - 10)},
            "future_issued": {"iat": str(int(time.time()) + 3600)},
            "nonce": {"nonce": "different-nonce"},
            "email_unverified": {"email_verified": "false"},
            "missing_subject": {"sub": ""},
            "missing_email": {"email": "not-an-email"},
        }
        for name, overrides in cases.items():
            with self.subTest(name=name):
                with self.assertRaises(OAuthError):
                    self._validate(id_token_claims(**overrides))

    @override_settings(MINI_ADMIN_GOOGLE_ALLOWED_DOMAINS=("example.org",))
    def test_domain_restriction_is_enforced(self):
        with self.assertRaises(OAuthError):
            self._validate(id_token_claims())

    def test_non_200_tokeninfo_response_is_rejected(self):
        with patch(
            "apps.mini_admin.google_oauth.requests.get",
            return_value=FakeResponse(400, {"error": "invalid_token"}),
        ):
            with self.assertRaises(OAuthError):
                validate_id_token("id-token", expected_nonce="expected-nonce")


@override_settings(**GOOGLE_SETTINGS)
class ResolveAuthorizedUserTests(MiniAdminTestCase):
    def claims(self, **overrides):
        values = {
            "sub": "google-subject-1",
            "email": "oauth@example.com",
            "email_domain": "example.com",
        }
        values.update(overrides)
        return values

    def test_unknown_email_is_not_created(self):
        before = User.objects.count()
        with self.assertRaises(OAuthError) as caught:
            resolve_authorized_user(self.claims())
        self.assertEqual(caught.exception.code, "user_not_found")
        self.assertEqual(User.objects.count(), before)
        self.assertFalse(MiniAdminIdentity.objects.exists())

    def test_user_without_group_is_not_authorized_or_linked(self):
        self.make_user("oauthuser", email="oauth@example.com", groups=())
        with self.assertRaises(OAuthError) as caught:
            resolve_authorized_user(self.claims())
        self.assertEqual(caught.exception.code, "not_authorized")
        self.assertFalse(MiniAdminIdentity.objects.exists())

    def test_inactive_user_is_rejected(self):
        self.make_user("oauthuser", email="oauth@example.com", is_active=False)
        with self.assertRaises(OAuthError) as caught:
            resolve_authorized_user(self.claims())
        self.assertEqual(caught.exception.code, "inactive_user")
        self.assertFalse(MiniAdminIdentity.objects.exists())

    def test_ambiguous_email_is_rejected(self):
        self.make_user("first", email="oauth@example.com")
        self.make_user("second", email="oauth@example.com")
        with self.assertRaises(OAuthError) as caught:
            resolve_authorized_user(self.claims())
        self.assertEqual(caught.exception.code, "ambiguous_email")

    def test_authorized_user_is_linked(self):
        user = self.make_user("oauthuser", email="oauth@example.com")
        resolved = resolve_authorized_user(self.claims())
        self.assertEqual(resolved, user)
        self.assertTrue(
            MiniAdminIdentity.objects.filter(
                user=user, google_subject="google-subject-1"
            ).exists()
        )

    def test_existing_subject_wins_and_updates_email(self):
        user = self.make_user("oauthuser", email="old@example.com")
        MiniAdminIdentity.objects.create(
            user=user,
            google_subject="google-subject-1",
            email="old@example.com",
        )
        resolved = resolve_authorized_user(
            self.claims(email="new@example.com")
        )
        self.assertEqual(resolved, user)
        identity = MiniAdminIdentity.objects.get(user=user)
        self.assertEqual(identity.email, "new@example.com")

    def test_subject_conflict_is_rejected(self):
        first = self.make_user("first", email="oauth@example.com")
        MiniAdminIdentity.objects.create(
            user=first,
            google_subject="different-subject",
            email="oauth@example.com",
        )
        with self.assertRaises(OAuthError) as caught:
            resolve_authorized_user(self.claims())
        self.assertEqual(caught.exception.code, "identity_conflict")
