import json
from datetime import date, datetime, time, timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.cache import cache
from django.db import connection
from django.http import HttpResponse
from django.test import Client, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from apps.authn.services import create_api_key
from apps.datasets.models import Dataset, DatasetVersion
from apps.evidence.models import (
    Claim,
    ClaimAssessment,
    ClaimEvidenceLink,
    EvidenceItem,
)
from apps.inspection.models import InspectionRun
from apps.intake.models import Artifact
from apps.mini_admin.auth import issue_mini_admin_cookie
from apps.mini_admin.constants import (
    MINI_ADMIN_ACCESS_GROUP,
    MINI_ADMIN_COOKIE_NAME,
    MINI_ADMIN_MANAGER_GROUP,
)
from apps.mini_admin.models import AdminMFADevice
from apps.organizations.models import Membership, Organization
from apps.readiness.models import ReadinessAssessment

from .definitions import METRIC_DEFINITIONS
from .filters import (
    AnalyticsFilterError,
    bucket_start,
    report_buckets,
    resolve_date_range,
)
from .services import build_intake_analytics
from .readiness import build_readiness_analytics
from .trust import build_trust_analytics

User = get_user_model()


class IntakeAnalyticsAPITests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.user = User.objects.create_user(
            username="analytics-owner", password="Strong-password-123"
        )
        self.organization = Organization.objects.create(
            name="Analytics org", slug="analytics-org"
        )
        Membership.objects.create(
            organization=self.organization,
            user=self.user,
            role=Membership.Role.OWNER,
        )
        self.dataset = Dataset.objects.create(
            organization=self.organization,
            name="Private dataset",
            created_by=self.user,
        )
        self.version = DatasetVersion.objects.create(
            dataset=self.dataset,
            version_number=1,
            created_by=self.user,
        )
        self.url = (
            f"/api/v1/organizations/{self.organization.pk}/analytics/intake/"
        )
        self.client.force_authenticate(self.user)

    # -- fixtures -------------------------------------------------------
    def create_artifact(self, state=Artifact.State.QUARANTINED, byte_size=16):
        artifact = Artifact.objects.create(
            dataset_version=self.version,
            file="opaque-key.csv",
            original_filename="private-name.csv",
            detected_format="csv",
            checksum_sha256="a" * 64,
            byte_size=byte_size,
            state=Artifact.State.QUARANTINED,
        )
        if state == Artifact.State.QUARANTINED:
            return artifact

        artifact.state = Artifact.State.SCANNING
        artifact.save(update_fields=["state", "updated_at"])
        if state == Artifact.State.SCANNING:
            return artifact

        if state in {Artifact.State.CLEAN, Artifact.State.APPROVED}:
            artifact.scanner_name = "test-scanner"
            artifact.scanner_version = "1.0"
            artifact.scan_details = {"result": "clean"}
            artifact.state = Artifact.State.CLEAN
            artifact.save(
                update_fields=[
                    "state",
                    "scanner_name",
                    "scanner_version",
                    "scan_details",
                    "updated_at",
                ]
            )
            if state == Artifact.State.CLEAN:
                return artifact
            artifact.state = Artifact.State.APPROVED
            artifact.save(update_fields=["state", "updated_at"])
            return artifact

        artifact.state = state
        artifact.save(update_fields=["state", "updated_at"])
        return artifact

    def create_inspection(self, state=InspectionRun.State.QUEUED):
        artifact = self.create_artifact(Artifact.State.CLEAN)
        run = InspectionRun.objects.create(
            organization=self.organization,
            dataset_version=self.version,
            artifact=artifact,
            requested_by=self.user,
            artifact_storage_key=artifact.file.name,
            artifact_checksum_sha256=artifact.checksum_sha256,
            artifact_byte_size=artifact.byte_size,
            verified_sha256=artifact.checksum_sha256,
            verified_byte_size=artifact.byte_size,
        )
        if state == InspectionRun.State.QUEUED:
            return run

        run.state = InspectionRun.State.RUNNING
        run.save(update_fields=["state"])
        if state == InspectionRun.State.RUNNING:
            return run

        run.state = state
        run.started_at = timezone.now()
        if state in {
            InspectionRun.State.COMPLETED,
            InspectionRun.State.FAILED,
            InspectionRun.State.CANCELLED,
        }:
            run.finished_at = timezone.now()
        run.save(update_fields=["state", "started_at", "finished_at"])
        return run

    def create_readiness(self, *, purpose, outcome):
        return ReadinessAssessment.objects.create(
            organization=self.organization,
            dataset_version=self.version,
            requested_by=self.user,
            subject_user=self.user,
            purpose=purpose,
            action="dataset.read",
            outcome=outcome,
            snapshot={"outcome": outcome},
            checksum_sha256="",
        )

    # -- calculations ---------------------------------------------------
    def test_intake_analytics_returns_tenant_scoped_aggregates(self):
        self.create_artifact(Artifact.State.QUARANTINED)
        self.create_artifact(Artifact.State.FAILED)
        self.create_artifact(Artifact.State.REJECTED)
        self.create_artifact(Artifact.State.CLEAN)
        self.create_artifact(Artifact.State.APPROVED)
        self.create_inspection(InspectionRun.State.COMPLETED)
        self.create_inspection(InspectionRun.State.QUEUED)
        self.create_inspection(InspectionRun.State.FAILED)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        # 5 manual artifacts + 3 clean artifacts created for inspections.
        self.assertEqual(response.data["summary"]["artifacts_received"], 8)
        self.assertEqual(response.data["summary"]["artifact_bytes_received"], 8 * 16)
        self.assertEqual(response.data["summary"]["artifacts_scanner_cleared"], 4)
        self.assertEqual(response.data["summary"]["artifacts_approved"], 1)
        self.assertEqual(response.data["summary"]["artifacts_failed"], 1)
        self.assertEqual(response.data["summary"]["artifacts_rejected"], 1)
        self.assertEqual(response.data["summary"]["inspection_runs"], 3)
        self.assertEqual(response.data["summary"]["inspection_failures"], 1)

        self.assertEqual(response.data["attention"]["pending_scan"], 1)
        self.assertEqual(response.data["attention"]["awaiting_approval"], 4)
        self.assertEqual(response.data["attention"]["failed_now"], 1)

        self.assertEqual(
            response.data["breakdowns"]["artifact_states"]["total"], 8
        )
        self.assertEqual(
            response.data["breakdowns"]["inspection_states"]["total"], 3
        )
        self.assertEqual(
            response.data["breakdowns"]["artifact_formats"]["total"], 8
        )

        self.assertEqual(len(response.data["chart_series"]), 2)
        received_chart = response.data["chart_series"][0]
        self.assertEqual(received_chart["key"], "artifacts_received")
        self.assertEqual(received_chart["total"], 8)
        self.assertEqual(response.data["chart_series"][1]["total"], 3)

        self.assertFalse(response.data["empty_state"]["is_empty"])
        self.assertFalse(response.data["partial"]["is_partial"])
        self.assertEqual(response.data["purpose"], "internal_quality_review")
        self.assertEqual(
            response.data["metrics"][0]["source_of_truth"],
            METRIC_DEFINITIONS[response.data["metrics"][0]["id"]][
                "source_of_truth"
            ],
        )
        for metric in response.data["metrics"]:
            self.assertEqual(
                metric["organization_scope_detail"]["organization_id"],
                str(self.organization.pk),
            )
            self.assertEqual(
                metric["freshness_reference"], "response.freshness.generated_at"
            )

        # No raw private data or identifiers leak into the aggregate payload.
        payload = json.dumps(response.data)
        self.assertNotIn("private-name.csv", payload)
        self.assertNotIn("opaque-key", payload)
        self.assertNotIn("checksum", payload.lower())

    def test_empty_period_reports_zeroes_and_explicit_empty_state(self):
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["summary"]["artifacts_received"], 0)
        self.assertEqual(response.data["summary"]["artifact_bytes_received"], 0)
        self.assertEqual(response.data["summary"]["inspection_runs"], 0)
        self.assertEqual(response.data["summary"]["readiness_assessments"], 0)
        self.assertEqual(
            response.data["breakdowns"]["artifact_states"]["total"], 0
        )
        self.assertTrue(response.data["empty_state"]["is_empty"])
        self.assertIn(
            "No intake activity", response.data["empty_state"]["message"]
        )
        self.assertEqual(response.data["chart_series"][0]["total"], 0)
        # The reporting period still spans the default window of buckets.
        self.assertEqual(len(response.data["daily"]), 30)

    def test_date_range_filters_the_reporting_period(self):
        recent = self.create_artifact(Artifact.State.QUARANTINED)
        old = self.create_artifact(Artifact.State.QUARANTINED)
        old_date = timezone.localdate() - timedelta(days=40)
        Artifact.objects.filter(pk=old.pk).update(
            created_at=timezone.make_aware(
                datetime.combine(old_date, time.min)
            )
        )

        default_response = self.client.get(self.url)
        self.assertEqual(default_response.data["summary"]["artifacts_received"], 1)

        filtered = self.client.get(
            self.url,
            {"start": old_date.isoformat(), "end": old_date.isoformat()},
        )
        self.assertEqual(filtered.status_code, 200)
        self.assertEqual(filtered.data["summary"]["artifacts_received"], 1)
        self.assertEqual(
            filtered.data["reporting_period"]["start"], old_date.isoformat()
        )
        self.assertEqual(
            filtered.data["reporting_period"]["end"], old_date.isoformat()
        )

    def test_invalid_filters_are_rejected(self):
        today = timezone.localdate()
        cases = [
            {"start": "not-a-date"},
            {
                "start": (today - timedelta(days=366)).isoformat(),
                "end": today.isoformat(),
            },
            {
                "start": today.isoformat(),
                "end": (today - timedelta(days=1)).isoformat(),
            },
            {"end": (today + timedelta(days=1)).isoformat()},
            {"granularity": "year"},
            {"purpose": "unspecified_profiling"},
        ]
        for params in cases:
            with self.subTest(params=params):
                response = self.client.get(self.url, params)
                self.assertEqual(response.status_code, 400)

    def test_purpose_is_echoed_and_allowlisted(self):
        response = self.client.get(self.url, {"purpose": "governance_review"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["purpose"], "governance_review")
        self.assertEqual(response.data["purpose_label"], "Governance review")

    def test_readiness_breakdown_uses_stored_outcomes_and_selected_purpose(self):
        self.create_readiness(
            purpose="internal_quality_review",
            outcome=ReadinessAssessment.Outcome.ELIGIBLE,
        )
        self.create_readiness(
            purpose="internal_quality_review",
            outcome=ReadinessAssessment.Outcome.BLOCKED,
        )
        self.create_readiness(
            purpose="research_analysis",
            outcome=ReadinessAssessment.Outcome.ELIGIBLE,
        )

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["summary"]["readiness_assessments"], 2)
        outcomes = {
            item["key"]: item["total"]
            for item in response.data["breakdowns"]["readiness_outcomes"]["items"]
        }
        self.assertEqual(outcomes[ReadinessAssessment.Outcome.ELIGIBLE], 1)
        self.assertEqual(outcomes[ReadinessAssessment.Outcome.BLOCKED], 1)

        research = self.client.get(
            self.url, {"purpose": "research_analysis"}
        )
        self.assertEqual(research.data["summary"]["readiness_assessments"], 1)
        self.assertNotIn("dataset_version_id", json.dumps(research.data))

    def test_data_quality_gaps_mark_the_report_as_partial(self):
        artifact = self.create_artifact(Artifact.State.CLEAN)
        Artifact.objects.filter(pk=artifact.pk).update(
            scanner_name="", scanner_version=""
        )
        completed = self.create_inspection(InspectionRun.State.COMPLETED)
        InspectionRun.objects.filter(pk=completed.pk).update(started_at=None)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.data["data_quality"]["artifacts_without_scanner_metadata"],
            1,
        )
        self.assertEqual(
            response.data["data_quality"]["completed_inspections_without_timing"],
            1,
        )
        self.assertTrue(response.data["partial"]["is_partial"])
        self.assertEqual(len(response.data["partial"]["notes"]), 2)

    def test_month_and_week_buckets_follow_the_selected_granularity(self):
        artifact = self.create_artifact(Artifact.State.QUARANTINED)
        old_date = timezone.localdate() - timedelta(days=45)
        Artifact.objects.filter(pk=artifact.pk).update(
            created_at=timezone.make_aware(
                datetime.combine(old_date, time.min)
            )
        )

        monthly = self.client.get(
            self.url,
            {
                "start": old_date.isoformat(),
                "end": timezone.localdate().isoformat(),
                "granularity": "month",
            },
        )
        self.assertEqual(monthly.status_code, 200)
        expected_months = report_buckets(
            old_date, timezone.localdate(), "month"
        )
        self.assertEqual(len(monthly.data["daily"]), len(expected_months))
        self.assertEqual(
            monthly.data["daily"][0]["date"],
            bucket_start(old_date, "month").isoformat(),
        )
        self.assertTrue(
            monthly.data["daily"][0]["label"]
            and " " in monthly.data["daily"][0]["label"]
        )

        weekly = self.client.get(
            self.url,
            {
                "start": old_date.isoformat(),
                "end": timezone.localdate().isoformat(),
                "granularity": "week",
            },
        )
        self.assertEqual(weekly.status_code, 200)
        self.assertTrue(weekly.data["daily"][0]["label"].startswith("Week of "))

    def test_query_count_is_bounded_and_does_not_loop_per_record(self):
        for state in (
            Artifact.State.QUARANTINED,
            Artifact.State.SCANNING,
            Artifact.State.FAILED,
            Artifact.State.REJECTED,
            Artifact.State.CLEAN,
        ):
            self.create_artifact(state)
        self.create_inspection(InspectionRun.State.COMPLETED)

        with CaptureQueriesContext(connection) as captured:
            response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        # A fixed set of aggregate queries regardless of row count.
        self.assertLessEqual(len(captured.captured_queries), 20)

    # -- tenant isolation and authorization -----------------------------
    def test_inactive_or_foreign_membership_cannot_read_analytics(self):
        other_org = Organization.objects.create(
            name="Other analytics org", slug="other-analytics-org"
        )
        foreign_url = f"/api/v1/organizations/{other_org.pk}/analytics/intake/"

        self.assertEqual(self.client.get(foreign_url).status_code, 404)
        Membership.objects.filter(
            organization=self.organization, user=self.user
        ).update(is_active=False)
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_api_key_must_match_tenant_and_have_analytics_scope(self):
        _, token = create_api_key(
            organization=self.organization,
            user=self.user,
            name="analytics key",
            scopes=[
                "analytics.read",
                "datasets.read",
                "inspection.read",
                "readiness.read",
            ],
        )
        other_org = Organization.objects.create(
            name="Key target org", slug="key-target-org"
        )
        Membership.objects.create(
            organization=other_org,
            user=self.user,
            role=Membership.Role.OWNER,
        )

        response = APIClient().get(
            self.url, HTTP_AUTHORIZATION=f"Bearer {token}"
        )
        foreign_response = APIClient().get(
            f"/api/v1/organizations/{other_org.pk}/analytics/intake/",
            HTTP_AUTHORIZATION=f"Bearer {token}",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(foreign_response.status_code, 404)

    def test_api_key_without_analytics_scope_is_forbidden(self):
        _, token = create_api_key(
            organization=self.organization,
            user=self.user,
            name="limited key",
            scopes=["datasets.read"],
        )

        response = APIClient().get(
            self.url, HTTP_AUTHORIZATION=f"Bearer {token}"
        )

        self.assertEqual(response.status_code, 403)

    def test_api_key_with_analytics_scope_but_without_domain_scopes_is_forbidden(self):
        _, token = create_api_key(
            organization=self.organization,
            user=self.user,
            name="analytics-only key",
            scopes=["analytics.read"],
        )

        response = APIClient().get(
            self.url, HTTP_AUTHORIZATION=f"Bearer {token}"
        )

        self.assertEqual(response.status_code, 403)

    def test_unauthenticated_request_is_rejected(self):
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get(self.url).status_code, 401)

    # -- caching and freshness ------------------------------------------
    @override_settings(SDIX_ANALYTICS_CACHE_SECONDS=60)
    def test_cache_is_reported_when_enabled(self):
        cache.clear()
        self.create_artifact(Artifact.State.QUARANTINED)

        first = self.client.get(self.url)
        second = self.client.get(self.url)

        self.assertEqual(first.status_code, 200)
        self.assertFalse(first.data["freshness"]["cache_hit"])
        self.assertEqual(first.data["freshness"]["cache_seconds"], 60)
        self.assertTrue(second.data["freshness"]["cache_hit"])
        self.assertEqual(first.data["summary"], second.data["summary"])


class AnalyticsFilterTests(TestCase):
    def test_resolve_date_range_defaults_and_bounds(self):
        today = date(2026, 12, 8)
        start, end = resolve_date_range(None, None, today=today)
        self.assertEqual(end, today)
        self.assertEqual((end - start).days, 29)

        with self.assertRaises(AnalyticsFilterError):
            resolve_date_range(None, None, granularity="year", today=today)
        with self.assertRaises(AnalyticsFilterError):
            resolve_date_range(
                today - timedelta(days=366), today, today=today
            )
        with self.assertRaises(AnalyticsFilterError):
            resolve_date_range(today, today - timedelta(days=1), today=today)

    def test_report_buckets_align_to_calendar_boundaries(self):
        monthly = report_buckets(
            date(2026, 1, 15), date(2026, 3, 2), "month"
        )
        self.assertEqual(
            monthly, [date(2026, 1, 1), date(2026, 2, 1), date(2026, 3, 1)]
        )
        weekly = report_buckets(date(2026, 1, 7), date(2026, 1, 20), "week")
        self.assertTrue(all(day.weekday() == 0 for day in weekly))


class AnalyticsServiceTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(username="svc-owner")
        self.organization = Organization.objects.create(
            name="Service org", slug="service-org"
        )
        Membership.objects.create(
            organization=self.organization,
            user=self.user,
            role=Membership.Role.OWNER,
        )

    def test_service_rejects_unknown_purpose(self):
        with self.assertRaises(ValueError):
            build_intake_analytics(
                organization=self.organization,
                purpose="not_allowed",
                start_date=timezone.localdate(),
                end_date=timezone.localdate(),
                granularity="day",
            )

    @override_settings(SDIX_ANALYTICS_CACHE_SECONDS=0)
    def test_service_does_not_cache_by_default(self):
        start, end = resolve_date_range(None, None)
        first = build_intake_analytics(
            organization=self.organization,
            purpose="internal_quality_review",
            start_date=start,
            end_date=end,
            granularity="day",
        )
        self.assertFalse(first["freshness"]["cache_hit"])
        self.assertEqual(first["freshness"]["cache_seconds"], 0)


class MiniAdminOrganizationAnalyticsTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = Client()
        self.user = User.objects.create_user(username="mini-analytics")
        self.access_group, _ = Group.objects.get_or_create(
            name=MINI_ADMIN_ACCESS_GROUP
        )
        self.manager_group, _ = Group.objects.get_or_create(
            name=MINI_ADMIN_MANAGER_GROUP
        )
        self.organization = Organization.objects.create(
            name="Mini analytics org", slug="mini-analytics-org"
        )
        Membership.objects.create(
            organization=self.organization,
            user=self.user,
            role=Membership.Role.OWNER,
        )

    def _set_cookie(self, user):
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

    def _url(self):
        return reverse(
            "mini_admin:organization_analytics",
            args=[self.organization.pk],
        )

    def test_manager_sees_analytics_page_with_accessible_table(self):
        self.user.groups.add(self.access_group, self.manager_group)
        self._set_cookie(self.user)

        response = self.client.get(self._url())

        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn("Intake activity table", content)
        self.assertIn('scope="col"', content)
        self.assertIn('role="img"', content)
        self.assertIn("Metric definitions", content)
        # Empty org still renders an explicit empty state, not fake data.
        self.assertIn("No intake activity", content)

    def test_non_manager_is_denied(self):
        self.user.groups.add(self.access_group)
        self._set_cookie(self.user)

        response = self.client.get(self._url())

        self.assertEqual(response.status_code, 403)

    def test_invalid_filters_render_an_error_state(self):
        self.user.groups.add(self.access_group, self.manager_group)
        self._set_cookie(self.user)

        response = self.client.get(self._url(), {"start": "not-a-date"})

        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('role="alert"', content)
        self.assertIn("Analytics filters", content)

    def test_organization_detail_links_to_analytics_for_managers(self):
        self.user.groups.add(self.access_group, self.manager_group)
        self._set_cookie(self.user)

        response = self.client.get(
            reverse(
                "mini_admin:organization_detail",
                args=[self.organization.pk],
            )
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self._url())

    def test_readiness_and_trust_sections_render_recorded_data(self):
        self.user.groups.add(self.access_group, self.manager_group)
        self._set_cookie(self.user)
        dataset = Dataset.objects.create(
            organization=self.organization,
            name="Mini readiness dataset",
            created_by=self.user,
        )
        version = DatasetVersion.objects.create(
            dataset=dataset, version_number=1, created_by=self.user
        )
        ReadinessAssessment.objects.create(
            organization=self.organization,
            dataset_version=version,
            requested_by=self.user,
            subject_user=self.user,
            purpose="internal_quality_review",
            action="dataset.read",
            outcome=ReadinessAssessment.Outcome.BLOCKED,
            snapshot={
                "outcome": ReadinessAssessment.Outcome.BLOCKED,
                "checks": [{"passed": True}, {"passed": False}],
                "blockers": ["policy_denied_for_intended_use"],
                "missing_evidence": ["rights"],
                "human_review_reasons": [],
                "conditions": [],
            },
            checksum_sha256="",
        )
        claim = Claim.objects.create(
            organization=self.organization,
            category=Claim.Category.ORIGIN,
            statement="A private declared statement.",
            created_by=self.user,
        )
        evidence = EvidenceItem.objects.create(
            organization=self.organization,
            kind=EvidenceItem.Kind.DECLARATION,
            title="Private evidence title",
            created_by=self.user,
        )
        ClaimEvidenceLink.objects.create(
            claim=claim,
            evidence=evidence,
            relation=ClaimEvidenceLink.Relation.SUPPORTS,
            created_by=self.user,
        )

        response = self.client.get(self._url())

        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn("Readiness drill-down", content)
        self.assertIn("Latest assessment per dataset version", content)
        self.assertIn("Readiness activity table", content)
        self.assertIn("Snapshot integrity", content)
        self.assertIn("Policy denied for intended use", content)
        self.assertIn("Trust and evidence", content)
        self.assertIn("Evidence coverage", content)
        self.assertIn("Claim and evidence activity table", content)
        self.assertIn("Unverified (Submitted)", content)
        self.assertIn('scope="col"', content)
        # Raw private declarations and evidence titles never render.
        self.assertNotIn("A private declared statement.", content)
        self.assertNotIn("Private evidence title", content)


class ReadinessAnalyticsAPITests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.user = User.objects.create_user(
            username="readiness-owner", password="Strong-password-123"
        )
        self.organization = Organization.objects.create(
            name="Readiness org", slug="readiness-org"
        )
        Membership.objects.create(
            organization=self.organization,
            user=self.user,
            role=Membership.Role.OWNER,
        )
        self.dataset = Dataset.objects.create(
            organization=self.organization,
            name="Readiness dataset",
            created_by=self.user,
        )
        self.versions = [
            DatasetVersion.objects.create(
                dataset=self.dataset,
                version_number=number,
                created_by=self.user,
            )
            for number in (1, 2, 3)
        ]
        self.url = (
            f"/api/v1/organizations/{self.organization.pk}"
            "/analytics/readiness/"
        )
        self.client.force_authenticate(self.user)

    def create_readiness(
        self,
        *,
        version=None,
        purpose="internal_quality_review",
        outcome=ReadinessAssessment.Outcome.ELIGIBLE,
        snapshot=None,
        engine_version="sdix-readiness-engine-0.1",
        profile_version="sdix-readiness-profiles-0.1",
    ):
        return ReadinessAssessment.objects.create(
            organization=self.organization,
            dataset_version=version or self.versions[0],
            requested_by=self.user,
            subject_user=self.user,
            purpose=purpose,
            action="dataset.read",
            outcome=outcome,
            engine_version=engine_version,
            profile_version=profile_version,
            snapshot=(
                snapshot
                if snapshot is not None
                else {"outcome": outcome, "checks": [], "blockers": []}
            ),
            checksum_sha256="",
        )

    def test_drilldown_shows_latest_assessment_per_version(self):
        older = self.create_readiness(
            snapshot={
                "outcome": ReadinessAssessment.Outcome.BLOCKED,
                "checks": [{"code": "scanner_clean", "passed": False}],
                "blockers": [
                    "policy_denied_for_intended_use",
                    "artifact_not_scanner_clean",
                ],
                "missing_evidence": ["rights"],
                "human_review_reasons": ["origin_contradictory_evidence"],
                "conditions": [],
            },
            outcome=ReadinessAssessment.Outcome.BLOCKED,
        )
        newer = self.create_readiness(
            snapshot={
                "outcome": ReadinessAssessment.Outcome.REVIEW,
                "checks": [
                    {"code": "a", "passed": True},
                    {"code": "b", "passed": False},
                    {"code": "c", "passed": True},
                ],
                "blockers": ["inspection_not_completed"],
                "missing_evidence": ["origin_supporting_evidence"],
                "human_review_reasons": ["origin_contradictory_evidence"],
                "conditions": ["finding_reference_list_limited_to_200"],
            },
            outcome=ReadinessAssessment.Outcome.REVIEW,
        )
        eligible = self.create_readiness(
            version=self.versions[1],
            outcome=ReadinessAssessment.Outcome.ELIGIBLE,
        )
        now = timezone.now()
        ReadinessAssessment.objects.filter(pk=older.pk).update(
            created_at=now - timedelta(days=2)
        )
        ReadinessAssessment.objects.filter(pk=newer.pk).update(
            created_at=now - timedelta(hours=1)
        )

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["summary"]["readiness_assessments"], 3)
        self.assertEqual(response.data["summary"]["readiness_versions"], 2)
        self.assertEqual(
            response.data["summary"]["readiness_latest_assessments"], 2
        )
        outcomes = {
            item["key"]: item["total"]
            for item in response.data["breakdowns"]["outcomes"]["items"]
        }
        self.assertEqual(outcomes[ReadinessAssessment.Outcome.BLOCKED], 1)
        self.assertEqual(outcomes[ReadinessAssessment.Outcome.REVIEW], 1)
        self.assertEqual(outcomes[ReadinessAssessment.Outcome.ELIGIBLE], 1)

        rows = {
            row["dataset_version_number"]: row
            for row in response.data["latest_assessments"]
        }
        self.assertEqual(set(rows), {1, 2})
        latest = rows[1]
        self.assertEqual(latest["assessment_id"], str(newer.pk))
        self.assertEqual(latest["outcome"], ReadinessAssessment.Outcome.REVIEW)
        self.assertEqual(latest["engine_version"], "sdix-readiness-engine-0.1")
        self.assertEqual(
            latest["profile_version"], "sdix-readiness-profiles-0.1"
        )
        self.assertTrue(latest["snapshot_integrity_ok"])
        self.assertEqual(latest["snapshot_sha256"], newer.checksum_sha256)
        self.assertEqual(latest["counts"]["checks_total"], 3)
        self.assertEqual(latest["counts"]["checks_passed"], 2)
        self.assertEqual(latest["counts"]["checks_failed"], 1)
        self.assertEqual(latest["counts"]["blockers"], 1)
        self.assertEqual(latest["counts"]["missing_evidence"], 1)
        self.assertEqual(latest["counts"]["human_review_reasons"], 1)
        self.assertEqual(latest["counts"]["conditions"], 1)
        self.assertEqual(rows[2]["assessment_id"], str(eligible.pk))

        # Frequencies use only the latest assessment per version.
        blocker_items = {
            item["key"]: item["total"]
            for item in response.data["breakdowns"]["blockers"]["items"]
        }
        self.assertEqual(blocker_items, {"inspection_not_completed": 1})
        self.assertEqual(
            response.data["summary"]["readiness_blocker_occurrences"], 1
        )
        self.assertEqual(
            response.data["summary"]["readiness_review_reason_occurrences"], 1
        )
        conditions = {
            item["key"]: item["total"]
            for item in response.data["breakdowns"]["conditions"]["items"]
        }
        self.assertEqual(conditions, {"finding_reference_list_limited_to_200": 1})

        payload = json.dumps(response.data)
        self.assertNotIn(str(self.versions[0].pk), payload)
        self.assertNotIn(str(self.versions[1].pk), payload)
        self.assertFalse(response.data["empty_state"]["is_empty"])
        for metric in response.data["metrics"]:
            self.assertEqual(
                metric["organization_scope_detail"]["organization_id"],
                str(self.organization.pk),
            )

    def test_purpose_filters_assessments_and_drilldown(self):
        self.create_readiness(
            outcome=ReadinessAssessment.Outcome.BLOCKED,
            purpose="internal_quality_review",
        )
        self.create_readiness(
            outcome=ReadinessAssessment.Outcome.ELIGIBLE,
            purpose="research_analysis",
        )

        default_response = self.client.get(self.url)
        research = self.client.get(self.url, {"purpose": "research_analysis"})

        self.assertEqual(
            default_response.data["summary"]["readiness_assessments"], 1
        )
        self.assertEqual(
            default_response.data["latest_assessments"][0]["outcome"],
            ReadinessAssessment.Outcome.BLOCKED,
        )
        self.assertEqual(research.data["purpose"], "research_analysis")
        self.assertEqual(
            research.data["summary"]["readiness_assessments"], 1
        )
        self.assertEqual(
            research.data["latest_assessments"][0]["outcome"],
            ReadinessAssessment.Outcome.ELIGIBLE,
        )

    def test_snapshot_integrity_and_metadata_gaps_mark_data_quality(self):
        valid = self.create_readiness()
        blank_metadata = self.create_readiness(
            version=self.versions[1],
            engine_version="",
            profile_version="",
        )
        missing_checksum = self.create_readiness(version=self.versions[2])
        ReadinessAssessment.objects.filter(pk=missing_checksum.pk).update(
            checksum_sha256=""
        )

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(valid.checksum_sha256)
        self.assertEqual(
            response.data["data_quality"]["readiness_snapshot_integrity_gaps"],
            1,
        )
        self.assertEqual(
            response.data["data_quality"]["readiness_incomplete_engine_metadata"],
            1,
        )
        self.assertEqual(
            response.data["data_quality"][
                "readiness_assessments_missing_checksum"
            ],
            1,
        )
        self.assertTrue(response.data["partial"]["is_partial"])
        self.assertEqual(len(response.data["partial"]["notes"]), 3)
        rows = {
            row["dataset_version_number"]: row
            for row in response.data["latest_assessments"]
        }
        self.assertFalse(rows[3]["snapshot_integrity_ok"])
        self.assertEqual(rows[3]["snapshot_sha256"], "")
        self.assertTrue(rows[1]["snapshot_integrity_ok"])

    def test_empty_period_reports_explicit_empty_state(self):
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["summary"]["readiness_assessments"], 0)
        self.assertEqual(response.data["summary"]["readiness_versions"], 0)
        self.assertEqual(response.data["latest_assessments"], [])
        self.assertTrue(response.data["empty_state"]["is_empty"])
        self.assertIn(
            "No stored readiness assessments",
            response.data["empty_state"]["message"],
        )
        self.assertFalse(response.data["latest_assessments_truncated"])
        self.assertTrue(response.data["metrics"])

    def test_latest_assessments_are_bounded_and_truncation_is_reported(self):
        self.create_readiness()
        self.create_readiness(version=self.versions[1])

        with patch("apps.analytics.readiness.MAX_LATEST_ASSESSMENTS", 1):
            response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data["latest_assessments"]), 1)
        self.assertTrue(response.data["latest_assessments_truncated"])
        self.assertTrue(response.data["partial"]["is_partial"])
        self.assertIn("additional version", response.data["partial"]["notes"][0])

    def test_query_count_is_bounded(self):
        self.create_readiness()
        self.create_readiness(version=self.versions[1])

        with CaptureQueriesContext(connection) as captured:
            response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertLessEqual(len(captured.captured_queries), 25)

    def test_foreign_or_inactive_membership_cannot_read_readiness(self):
        other_org = Organization.objects.create(
            name="Other readiness org", slug="other-readiness-org"
        )
        foreign_url = (
            f"/api/v1/organizations/{other_org.pk}/analytics/readiness/"
        )

        self.assertEqual(self.client.get(foreign_url).status_code, 404)
        Membership.objects.filter(
            organization=self.organization, user=self.user
        ).update(is_active=False)
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_api_key_requires_analytics_and_domain_scopes(self):
        _, full_token = create_api_key(
            organization=self.organization,
            user=self.user,
            name="readiness full key",
            scopes=[
                "analytics.read",
                "datasets.read",
                "inspection.read",
                "readiness.read",
            ],
        )
        _, limited_token = create_api_key(
            organization=self.organization,
            user=self.user,
            name="readiness limited key",
            scopes=["analytics.read", "datasets.read", "inspection.read"],
        )
        _, no_analytics_token = create_api_key(
            organization=self.organization,
            user=self.user,
            name="readiness no analytics key",
            scopes=["datasets.read", "inspection.read", "readiness.read"],
        )

        full = APIClient().get(
            self.url, HTTP_AUTHORIZATION=f"Bearer {full_token}"
        )
        limited = APIClient().get(
            self.url, HTTP_AUTHORIZATION=f"Bearer {limited_token}"
        )
        no_analytics = APIClient().get(
            self.url, HTTP_AUTHORIZATION=f"Bearer {no_analytics_token}"
        )

        self.assertEqual(full.status_code, 200)
        self.assertEqual(limited.status_code, 403)
        self.assertEqual(no_analytics.status_code, 403)

    def test_unauthenticated_request_is_rejected(self):
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get(self.url).status_code, 401)

    def test_service_rejects_unknown_purpose(self):
        with self.assertRaises(ValueError):
            build_readiness_analytics(
                organization=self.organization,
                purpose="not_allowed",
                start_date=timezone.localdate(),
                end_date=timezone.localdate(),
                granularity="day",
            )


class TrustAnalyticsAPITests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.user = User.objects.create_user(
            username="trust-owner", password="Strong-password-123"
        )
        self.reviewer = User.objects.create_user(username="trust-reviewer")
        self.organization = Organization.objects.create(
            name="Trust org", slug="trust-org"
        )
        Membership.objects.create(
            organization=self.organization,
            user=self.user,
            role=Membership.Role.OWNER,
        )
        Membership.objects.create(
            organization=self.organization,
            user=self.reviewer,
            role=Membership.Role.AUDITOR,
        )
        self.url = (
            f"/api/v1/organizations/{self.organization.pk}/analytics/trust/"
        )
        self.client.force_authenticate(self.user)

    def create_claim(self, category=Claim.Category.ORIGIN, statement="claim"):
        return Claim.objects.create(
            organization=self.organization,
            category=category,
            statement=statement,
            created_by=self.user,
        )

    def create_evidence(
        self,
        kind=EvidenceItem.Kind.DECLARATION,
        checksum="a" * 64,
        title="evidence",
    ):
        return EvidenceItem.objects.create(
            organization=self.organization,
            kind=kind,
            title=title,
            checksum_sha256=checksum,
            created_by=self.user,
        )

    def link(self, claim, evidence, relation):
        return ClaimEvidenceLink.objects.create(
            claim=claim,
            evidence=evidence,
            relation=relation,
            created_by=self.user,
        )

    def assess(self, claim, status, method=ClaimAssessment.Method.HUMAN):
        return ClaimAssessment.objects.create(
            claim=claim,
            status=status,
            method=method,
            rationale="Recorded review.",
            reviewer=self.reviewer,
        )

    def test_trust_summary_and_coverage_from_recorded_links(self):
        supported = self.create_claim(Claim.Category.ORIGIN)
        support_evidence = self.create_evidence()
        self.link(
            supported, support_evidence, ClaimEvidenceLink.Relation.SUPPORTS
        )
        self.assess(supported, ClaimAssessment.Status.VERIFIED)

        unsupported = self.create_claim(Claim.Category.RIGHTS)
        self.assess(unsupported, ClaimAssessment.Status.CORROBORATED)

        unassessed = self.create_claim(Claim.Category.CONSENT)

        context_only = self.create_claim(
            Claim.Category.QUALITY, statement="private-claim-statement"
        )
        context_evidence = self.create_evidence(
            kind=EvidenceItem.Kind.REVIEW_NOTE,
            checksum="",
            title="private-evidence-title",
        )
        self.link(
            context_only, context_evidence, ClaimEvidenceLink.Relation.CONTEXT
        )

        contradicted = self.create_claim(Claim.Category.ORIGIN)
        contradicted_support = self.create_evidence(
            kind=EvidenceItem.Kind.PROTOCOL
        )
        contradiction = self.create_evidence(kind=EvidenceItem.Kind.LOG)
        self.link(
            contradicted,
            contradicted_support,
            ClaimEvidenceLink.Relation.SUPPORTS,
        )
        self.link(
            contradicted,
            contradiction,
            ClaimEvidenceLink.Relation.CONTRADICTS,
        )
        self.assess(contradicted, ClaimAssessment.Status.VERIFIED)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        summary = response.data["summary"]
        self.assertEqual(summary["claims_received"], 5)
        self.assertEqual(summary["claims_verified"], 2)
        self.assertEqual(summary["claims_corroborated"], 1)
        self.assertEqual(summary["claims_unverified"], 2)
        self.assertEqual(summary["claims_disputed"], 0)
        self.assertEqual(summary["claims_rejected"], 0)
        self.assertEqual(summary["claims_expired"], 0)
        self.assertEqual(summary["claims_superseded"], 0)
        self.assertEqual(summary["evidence_items_received"], 4)
        self.assertEqual(summary["claim_assessments_recorded"], 3)

        coverage = response.data["coverage"]
        self.assertEqual(coverage["claims_with_supporting_evidence"], 2)
        self.assertEqual(coverage["claims_without_supporting_evidence"], 3)
        self.assertEqual(coverage["claims_with_contradicting_evidence"], 1)
        self.assertEqual(coverage["claims_accepted_without_support"], 1)
        self.assertEqual(coverage["claims_with_context_only"], 1)
        self.assertEqual(coverage["claims_without_any_evidence"], 2)
        self.assertEqual(coverage["verified_claims_with_contradiction"], 1)
        self.assertEqual(coverage["corroborated_claims_with_contradiction"], 0)
        self.assertEqual(
            response.data["data_quality"]["evidence_items_missing_checksum"], 1
        )

        statuses = {
            item["key"]: item["total"]
            for item in response.data["breakdowns"]["claim_statuses"]["items"]
        }
        self.assertEqual(statuses[ClaimAssessment.Status.VERIFIED], 2)
        self.assertEqual(statuses[ClaimAssessment.Status.CORROBORATED], 1)
        self.assertEqual(statuses[ClaimAssessment.Status.SUBMITTED], 2)
        self.assertEqual(statuses[ClaimAssessment.Status.DISPUTED], 0)

        kinds = {
            item["key"]: item["total"]
            for item in response.data["breakdowns"]["evidence_kinds"]["items"]
        }
        self.assertEqual(kinds[EvidenceItem.Kind.DECLARATION], 1)
        self.assertEqual(kinds[EvidenceItem.Kind.PROTOCOL], 1)
        self.assertEqual(kinds[EvidenceItem.Kind.LOG], 1)
        self.assertEqual(kinds[EvidenceItem.Kind.REVIEW_NOTE], 1)

        origins = {
            row["key"]: row for row in response.data["claim_category_coverage"]
        }[Claim.Category.ORIGIN]
        self.assertEqual(origins["claims"], 2)
        self.assertEqual(origins["with_support"], 2)
        self.assertEqual(origins["verified"], 2)
        self.assertEqual(origins["with_contradiction"], 1)

        self.assertTrue(response.data["partial"]["is_partial"])
        self.assertEqual(len(response.data["review_signals"]), 2)
        payload = json.dumps(response.data)
        self.assertNotIn("private-claim-statement", payload)
        self.assertNotIn("private-evidence-title", payload)
        self.assertNotIn("a" * 64, payload)
        self.assertFalse(response.data["empty_state"]["is_empty"])

    def test_latest_assessment_status_wins(self):
        claim = self.create_claim()
        older = self.assess(claim, ClaimAssessment.Status.SUBMITTED)
        newer = self.assess(claim, ClaimAssessment.Status.DISPUTED)
        now = timezone.now()
        ClaimAssessment.objects.filter(pk=older.pk).update(
            created_at=now - timedelta(days=1)
        )
        ClaimAssessment.objects.filter(pk=newer.pk).update(
            created_at=now - timedelta(hours=1)
        )

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["summary"]["claims_disputed"], 1)
        self.assertEqual(response.data["summary"]["claims_unverified"], 0)

    def test_unverified_claims_are_labelled_and_purpose_is_echoed(self):
        self.create_claim()

        default_response = self.client.get(self.url)
        governance = self.client.get(
            self.url, {"purpose": "governance_review"}
        )

        self.assertEqual(default_response.status_code, 200)
        self.assertEqual(default_response.data["summary"]["claims_unverified"], 1)
        self.assertEqual(governance.data["purpose"], "governance_review")
        self.assertEqual(
            governance.data["summary"]["claims_received"],
            default_response.data["summary"]["claims_received"],
        )

    def test_tenant_isolation_excludes_foreign_claims(self):
        self.create_claim()
        other_org = Organization.objects.create(
            name="Foreign trust org", slug="foreign-trust-org"
        )
        other_user = User.objects.create_user(username="foreign-trust")
        Membership.objects.create(
            organization=other_org,
            user=other_user,
            role=Membership.Role.OWNER,
        )
        Claim.objects.create(
            organization=other_org,
            category=Claim.Category.OTHER,
            statement="foreign",
            created_by=other_user,
        )
        EvidenceItem.objects.create(
            organization=other_org,
            kind=EvidenceItem.Kind.OTHER,
            title="foreign",
            created_by=other_user,
        )

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["summary"]["claims_received"], 1)
        self.assertEqual(response.data["summary"]["evidence_items_received"], 0)

    def test_empty_period_reports_explicit_empty_state(self):
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["summary"]["claims_received"], 0)
        self.assertEqual(response.data["coverage"]["claims_without_any_evidence"], 0)
        self.assertTrue(response.data["empty_state"]["is_empty"])
        self.assertIn(
            "No claims", response.data["empty_state"]["message"]
        )
        self.assertTrue(response.data["metrics"])

    def test_query_count_is_bounded(self):
        claim = self.create_claim()
        evidence = self.create_evidence()
        self.link(claim, evidence, ClaimEvidenceLink.Relation.SUPPORTS)
        self.assess(claim, ClaimAssessment.Status.VERIFIED)
        self.create_claim(Claim.Category.RIGHTS)

        with CaptureQueriesContext(connection) as captured:
            response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertLessEqual(len(captured.captured_queries), 30)

    def test_foreign_or_inactive_membership_cannot_read_trust(self):
        other_org = Organization.objects.create(
            name="Other trust org", slug="other-trust-org"
        )
        foreign_url = f"/api/v1/organizations/{other_org.pk}/analytics/trust/"

        self.assertEqual(self.client.get(foreign_url).status_code, 404)
        Membership.objects.filter(
            organization=self.organization, user=self.user
        ).update(is_active=False)
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_api_key_requires_analytics_and_claims_scopes(self):
        _, full_token = create_api_key(
            organization=self.organization,
            user=self.user,
            name="trust full key",
            scopes=["analytics.read", "datasets.read", "claims.read"],
        )
        _, limited_token = create_api_key(
            organization=self.organization,
            user=self.user,
            name="trust limited key",
            scopes=["analytics.read", "datasets.read"],
        )
        _, no_analytics_token = create_api_key(
            organization=self.organization,
            user=self.user,
            name="trust no analytics key",
            scopes=["datasets.read", "claims.read"],
        )

        full = APIClient().get(
            self.url, HTTP_AUTHORIZATION=f"Bearer {full_token}"
        )
        limited = APIClient().get(
            self.url, HTTP_AUTHORIZATION=f"Bearer {limited_token}"
        )
        no_analytics = APIClient().get(
            self.url, HTTP_AUTHORIZATION=f"Bearer {no_analytics_token}"
        )

        self.assertEqual(full.status_code, 200)
        self.assertEqual(limited.status_code, 403)
        self.assertEqual(no_analytics.status_code, 403)

    def test_api_key_for_foreign_organization_is_not_found(self):
        other_org = Organization.objects.create(
            name="Key trust org", slug="key-trust-org"
        )
        _, token = create_api_key(
            organization=self.organization,
            user=self.user,
            name="trust foreign key",
            scopes=["analytics.read", "datasets.read", "claims.read"],
        )

        response = APIClient().get(
            f"/api/v1/organizations/{other_org.pk}/analytics/trust/",
            HTTP_AUTHORIZATION=f"Bearer {token}",
        )

        self.assertEqual(response.status_code, 404)

    def test_unauthenticated_request_is_rejected(self):
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get(self.url).status_code, 401)

    def test_service_rejects_unknown_purpose(self):
        with self.assertRaises(ValueError):
            build_trust_analytics(
                organization=self.organization,
                purpose="not_allowed",
                start_date=timezone.localdate(),
                end_date=timezone.localdate(),
                granularity="day",
            )
