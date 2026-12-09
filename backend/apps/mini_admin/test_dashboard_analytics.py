from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser, Group
from django.core.cache import cache
from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.audit.models import AuditEvent
from apps.datasets.models import Dataset, DatasetVersion
from apps.inspection.models import InspectionRun
from apps.intake.models import Artifact
from apps.mini_admin.models import AdminMFADevice
from apps.organizations.models import Membership, Organization
from apps.projects.models import ResearchProject

from .audit import record_mini_admin_event
from .auth import issue_mini_admin_cookie
from .constants import (
    FULL_DJANGO_ADMIN_GROUP,
    MINI_ADMIN_ACCESS_GROUP,
    MINI_ADMIN_COOKIE_NAME,
    MINI_ADMIN_MANAGER_GROUP,
)
from .dashboard_analytics import (
    DashboardFilterError,
    build_dashboard_analytics,
    build_dashboard_summary,
    django_admin_analytics_permission,
    django_admin_dashboard_callback,
)

User = get_user_model()


def _force_admin_login_with_mfa(client, user):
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
    session["_sdix_admin_mfa_credential_version"] = device.credential_version
    session.save()


@override_settings(
    CACHES={
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "mini-admin-analytics-tests",
        }
    }
)
class DashboardAnalyticsTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(username="analyst", password="safe-password")
        self.organization = Organization.objects.create(
            name="Example Organization", slug="example-organization"
        )
        Membership.objects.create(
            organization=self.organization,
            user=self.user,
            role=Membership.Role.OWNER,
        )
        self.dataset = Dataset.objects.create(
            organization=self.organization,
            name="Example Dataset",
            created_by=self.user,
        )
        self.version = DatasetVersion.objects.create(
            dataset=self.dataset,
            version_number=1,
            created_by=self.user,
        )
        self.artifact = Artifact.objects.create(
            dataset_version=self.version,
            file="organizations/example/dataset/example.csv",
            original_filename="example.csv",
            detected_format="csv",
            checksum_sha256="a" * 64,
            byte_size=1234,
            state=Artifact.State.QUARANTINED,
        )
        self.artifact.state = Artifact.State.SCANNING
        self.artifact.save()
        self.artifact.state = Artifact.State.CLEAN
        self.artifact.scanner_name = "test-scanner"
        self.artifact.scanner_version = "1"
        self.artifact.scan_details = {"result": "clean"}
        self.artifact.save()
        self.inspection = InspectionRun.objects.create(
            organization=self.organization,
            dataset_version=self.version,
            artifact=self.artifact,
            requested_by=self.user,
        )
        self.project = ResearchProject.objects.create(
            organization=self.organization,
            title="Example Project",
            created_by=self.user,
        )
        AuditEvent.objects.create(
            organization=self.organization,
            actor=self.user,
            event_type="dataset_created",
            target_type="dataset",
            target_id=str(self.dataset.pk),
        )
        record_mini_admin_event(event_type="login_success", actor=self.user)
        record_mini_admin_event(event_type="django_admin_login_failed")

    def test_metrics_and_daily_series_are_database_derived(self):
        today = timezone.localdate().isoformat()
        analytics = build_dashboard_analytics(start=today, end=today)

        self.assertEqual(analytics["user_count"], 1)
        self.assertEqual(analytics["active_user_count"], 1)
        self.assertEqual(analytics["organization_count"], 1)
        self.assertEqual(analytics["active_membership_count"], 1)
        self.assertEqual(analytics["dataset_count"], 1)
        self.assertEqual(analytics["dataset_version_count"], 1)
        self.assertEqual(analytics["project_count"], 1)
        self.assertEqual(analytics["artifact_count"], 1)
        self.assertEqual(analytics["artifact_bytes"], 1234)
        self.assertEqual(analytics["inspection_count"], 1)
        self.assertEqual(analytics["audit_event_count"], 1)
        self.assertEqual(analytics["successful_admin_login_count"], 1)
        self.assertEqual(analytics["failed_admin_login_count"], 1)
        self.assertTrue(analytics["has_activity"])
        self.assertEqual(analytics["series"]["datasets"]["total"], 1)
        self.assertEqual(analytics["series"]["artifacts"]["total"], 1)
        self.assertEqual(analytics["series"]["inspection_runs"]["total"], 1)
        self.assertEqual(analytics["daily"][0]["datasets"], 1)
        self.assertEqual(analytics["daily"][0]["datasets_x"], 0)
        self.assertGreaterEqual(analytics["daily"][0]["datasets_y"], 0)
        self.assertEqual(analytics["audit_event_count"], 1)
        dataset_slice = next(
            item for item in analytics["dataset_states"]["items"] if item["total"]
        )
        self.assertEqual(dataset_slice["percentage"], 100)
        self.assertEqual(dataset_slice["path"].count("A 48"), 2)

    def test_date_range_excludes_events_outside_the_selected_window(self):
        end = (timezone.localdate() - timedelta(days=1)).isoformat()
        start = (timezone.localdate() - timedelta(days=3)).isoformat()
        analytics = build_dashboard_analytics(start=start, end=end)
        self.assertEqual(analytics["audit_event_count"], 0)
        self.assertEqual(analytics["series"]["audit_events"]["total"], 0)

    def test_invalid_or_unbounded_date_filters_are_rejected(self):
        with self.assertRaises(DashboardFilterError):
            build_dashboard_analytics(start="not-a-date")

        with self.assertRaises(DashboardFilterError):
            build_dashboard_analytics(start="2020-01-01", end="2022-01-01")

    def test_calendar_granularity_and_comparison_are_applied(self):
        today = timezone.localdate()
        report = build_dashboard_analytics(
            start=today.isoformat(),
            end=today.isoformat(),
            granularity="month",
        )

        self.assertEqual(report["granularity"], "month")
        self.assertEqual(len(report["daily"]), 1)
        self.assertEqual(report["daily"][0]["date"].day, 1)
        dataset_comparison = next(
            item for item in report["comparison"] if item["key"] == "datasets"
        )
        self.assertEqual(dataset_comparison["current"], 1)
        self.assertGreaterEqual(dataset_comparison["previous"], 0)
        self.assertTrue(report["chart_series"])
        self.assertEqual(report["dataset_states"]["total"], 1)

        without_comparison = build_dashboard_analytics(
            start=today.isoformat(), end=today.isoformat(), compare=False
        )
        self.assertEqual(without_comparison["comparison"], [])

    def test_completed_inspection_duration_is_measured_for_selected_period(self):
        started_at = timezone.now() - timedelta(seconds=30)
        self.inspection.started_at = started_at
        self.inspection.state = InspectionRun.State.RUNNING
        self.inspection.save(update_fields=["started_at", "state"])
        self.inspection.finished_at = timezone.now()
        self.inspection.state = InspectionRun.State.COMPLETED
        self.inspection.save(update_fields=["finished_at", "state"])

        today = timezone.localdate().isoformat()
        analytics = build_dashboard_analytics(start=today, end=today)

        self.assertIsNotNone(analytics["average_inspection_duration_seconds"])
        self.assertGreater(analytics["average_inspection_duration_seconds"], 0)


class EmptyDashboardAnalyticsTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_empty_platform_data_returns_zero_values_and_empty_series(self):
        analytics = build_dashboard_analytics()

        self.assertEqual(analytics["user_count"], 0)
        self.assertEqual(analytics["organization_count"], 0)
        self.assertEqual(analytics["dataset_count"], 0)
        self.assertEqual(analytics["artifact_count"], 0)
        self.assertEqual(analytics["inspection_count"], 0)
        self.assertEqual(analytics["audit_event_count"], 0)
        self.assertFalse(analytics["has_activity"])
        self.assertEqual(analytics["series"]["datasets"]["total"], 0)
        self.assertEqual(build_dashboard_summary()["user_count"], 0)


class DashboardAnalyticsPermissionTests(SimpleTestCase):
    def test_unauthorized_callback_does_not_query_or_expose_metrics(self):
        request = RequestFactory().get("/")
        request.user = AnonymousUser()
        context = {}

        with patch(
            "apps.mini_admin.dashboard_analytics.build_dashboard_summary"
        ) as build_summary:
            result = django_admin_dashboard_callback(request, context)

        self.assertIs(result, context)
        self.assertFalse(context["sdix_analytics_authorized"])
        self.assertNotIn("sdix_dashboard_summary", context)
        build_summary.assert_not_called()


class DashboardRenderingTests(TestCase):
    def setUp(self):
        cache.clear()

    def authenticate_mini_admin(self, user):
        device, _ = AdminMFADevice.objects.update_or_create(
            user=user,
            defaults={
                "encrypted_secret": b"test-encrypted-factor",
                "state": AdminMFADevice.State.CONFIRMED,
                "credential_version": 1,
            },
        )
        response = HttpResponse()
        issue_mini_admin_cookie(
            response,
            user,
            credential_version=device.credential_version,
        )
        self.client.cookies[MINI_ADMIN_COOKIE_NAME] = response.cookies[
            MINI_ADMIN_COOKIE_NAME
        ].value

    def test_mini_admin_dashboard_is_a_concise_operational_overview(self):
        user = User.objects.create_user(
            username="mini-dashboard", password="safe-password"
        )
        group, _ = Group.objects.get_or_create(name=MINI_ADMIN_ACCESS_GROUP)
        user.groups.add(group)

        self.authenticate_mini_admin(user)
        response = self.client.get(reverse("mini_admin:dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Operational indicators")
        self.assertContains(response, "Critical security notifications")
        self.assertNotContains(response, "analytics-line-chart")
        self.assertNotContains(response, "Platform activity")
        self.assertNotContains(response, "Analytics &amp; Intelligence")

    def test_native_admin_dashboard_is_concise_and_links_to_analytics(self):
        cache.clear()
        staff = User.objects.create_superuser(
            username="dashboard-superuser",
            email="dashboard@example.org",
            password="safe-password",
        )
        _force_admin_login_with_mfa(self.client, staff)

        response = self.client.get(reverse("admin:index"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Operational overview")
        self.assertContains(response, "Open Analytics &amp; Intelligence")
        self.assertContains(response, reverse("admin_analytics"))
        self.assertNotContains(response, "analytics-line-chart")
        self.assertContains(response, "Administration")

    def test_native_admin_staff_without_analytics_permission_sees_no_metrics(self):
        staff = User.objects.create_user(
            username="limited-staff",
            password="safe-password",
            is_staff=True,
        )
        _force_admin_login_with_mfa(self.client, staff)

        response = self.client.get(reverse("admin:index"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Platform-wide analytics are available only")
        self.assertNotContains(response, "Operational overview")
        self.assertNotContains(response, "Analytics &amp; Intelligence")
        self.assertNotContains(response, reverse("admin_analytics"))

        analytics = self.client.get(reverse("admin_analytics"))
        self.assertEqual(analytics.status_code, 403)
        self.assertNotContains(
            analytics, "1. Platform Analytics", status_code=403
        )


class AnalyticsPageAccessTests(TestCase):
    def setUp(self):
        cache.clear()

    def _set_mini_admin_cookie(self, user):
        device, _ = AdminMFADevice.objects.update_or_create(
            user=user,
            defaults={
                "encrypted_secret": b"test-encrypted-factor",
                "state": AdminMFADevice.State.CONFIRMED,
                "credential_version": 1,
            },
        )
        response = HttpResponse()
        issue_mini_admin_cookie(
            response,
            user,
            credential_version=device.credential_version,
        )
        self.client.cookies[MINI_ADMIN_COOKIE_NAME] = response.cookies[
            MINI_ADMIN_COOKIE_NAME
        ].value

    def test_mini_admin_manager_can_view_filtered_analytics_and_export(self):
        manager = User.objects.create_user(username="mini-manager")
        group, _ = Group.objects.get_or_create(name=MINI_ADMIN_MANAGER_GROUP)
        access_group, _ = Group.objects.get_or_create(name=MINI_ADMIN_ACCESS_GROUP)
        manager.groups.add(access_group, group)
        self._set_mini_admin_cookie(manager)
        today = timezone.localdate().isoformat()

        dashboard = self.client.get(reverse("mini_admin:dashboard"))
        self.assertEqual(dashboard.status_code, 200)
        self.assertContains(dashboard, "Open Analytics &amp; Intelligence")
        self.assertContains(dashboard, 'class="button button-primary"')
        self.assertContains(dashboard, reverse("mini_admin:analytics"))

        response = self.client.get(
            reverse("mini_admin:analytics"),
            {"start": today, "end": today, "granularity": "week"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "1. Platform Analytics")
        self.assertContains(response, "7. Operational Performance Analytics")
        self.assertContains(response, "Weekly")
        self.assertContains(response, "Export aggregate CSV")

        export = self.client.get(
            reverse("mini_admin:analytics"),
            {"start": today, "end": today, "format": "csv"},
        )
        self.assertEqual(export.status_code, 200)
        self.assertTrue(export["Content-Type"].startswith("text/csv"))
        self.assertIn(b"Selected period", export.content)

    def test_mini_admin_non_manager_cannot_view_or_export_analytics(self):
        user = User.objects.create_user(username="mini-member")
        group, _ = Group.objects.get_or_create(name=MINI_ADMIN_ACCESS_GROUP)
        user.groups.add(group)
        self._set_mini_admin_cookie(user)

        dashboard = self.client.get(reverse("mini_admin:dashboard"))
        self.assertEqual(dashboard.status_code, 200)
        self.assertNotContains(dashboard, "Analytics &amp; Intelligence")
        self.assertNotContains(dashboard, reverse("mini_admin:analytics"))

        page = self.client.get(reverse("mini_admin:analytics"))
        export = self.client.get(
            reverse("mini_admin:analytics"), {"format": "csv"}
        )
        self.assertEqual(page.status_code, 403)
        self.assertNotContains(page, "1. Platform Analytics", status_code=403)
        self.assertEqual(export.status_code, 403)

    def test_django_admin_analytics_requires_staff_and_explicit_analytics_role(self):
        limited_staff = User.objects.create_user(
            username="limited-analytics-staff", is_staff=True
        )
        _force_admin_login_with_mfa(self.client, limited_staff)
        denied = self.client.get(reverse("admin_analytics"))
        self.assertEqual(denied.status_code, 403)

        full_admin = User.objects.create_user(
            username="full-analytics-admin", is_staff=True
        )
        group, _ = Group.objects.get_or_create(name=FULL_DJANGO_ADMIN_GROUP)
        full_admin.groups.add(group)
        _force_admin_login_with_mfa(self.client, full_admin)

        dashboard = self.client.get(reverse("admin:index"))
        self.assertEqual(dashboard.status_code, 200)
        self.assertContains(dashboard, "Open Analytics &amp; Intelligence")
        self.assertContains(dashboard, 'class="sdix-analytics-button"')
        self.assertContains(dashboard, reverse("admin_analytics"))

        today = timezone.localdate().isoformat()
        response = self.client.get(
            reverse("admin_analytics"),
            {"start": today, "end": today, "granularity": "year"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "1. Platform Analytics")
        self.assertContains(response, "5. Storage and Infrastructure Analytics")
        self.assertContains(response, "7. Operational Performance Analytics")

        export = self.client.get(
            reverse("admin_analytics"),
            {"start": today, "end": today, "format": "csv"},
        )
        self.assertEqual(export.status_code, 200)
        self.assertTrue(export["Content-Type"].startswith("text/csv"))

    def test_unfold_navigation_permission_matches_analytics_view_permission(self):
        request = RequestFactory().get("/")
        request.user = AnonymousUser()
        self.assertFalse(django_admin_analytics_permission(request))

        staff = User.objects.create_user(
            username="unfold-analytics-staff", is_staff=True
        )
        group, _ = Group.objects.get_or_create(name=FULL_DJANGO_ADMIN_GROUP)
        staff.groups.add(group)
        request.user = staff
        self.assertTrue(django_admin_analytics_permission(request))