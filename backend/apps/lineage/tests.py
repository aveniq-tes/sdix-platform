
import uuid
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient
from apps.organizations.models import Organization, Membership
from apps.datasets.models import Dataset, DatasetVersion
from apps.authn.services import create_api_key
from .models import (
    LineageEvent,
    LineageDatasetNode,
    LineageEventDataset,
    LineageMappingHistory,
)

User = get_user_model()


class OpenLineageIngestTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="lineage-owner",
            password="Strong-password-123",
        )
        self.org = Organization.objects.create(
            name="Lineage Org",
            slug="lineage-org",
        )
        Membership.objects.create(
            organization=self.org,
            user=self.user,
            role="owner",
        )
        self.dataset = Dataset.objects.create(
            organization=self.org,
            name="Mapped table",
            created_by=self.user,
        )
        self.version = DatasetVersion.objects.create(
            dataset=self.dataset,
            version_number=1,
            created_by=self.user,
        )
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.event_url = "/api/v1/lineage/"
        self.payload = {
            "eventType": "COMPLETE",
            "eventTime": "2026-11-27T10:00:00Z",
            "run": {
                "runId": str(uuid.uuid4()),
                "facets": {
                    "testFacet": {
                        "privateValue": "must not persist"
                    }
                },
            },
            "job": {
                "namespace": "test-pipeline",
                "name": "clean-table",
                "facets": {
                    "documentation": {
                        "description": "demo"
                    }
                },
            },
            "inputs": [
                {
                    "namespace": "postgres://warehouse",
                    "name": "raw.customers",
                    "facets": {
                        "schema": {
                            "fields": [{"name": "email"}]
                        }
                    },
                }
            ],
            "outputs": [
                {
                    "namespace": "postgres://warehouse",
                    "name": "clean.customers",
                }
            ],
            "producer": "https://example.org/producer",
            "schemaURL": (
                "https://openlineage.io/spec/1-0-0/"
                "OpenLineage.json#/definitions/RunEvent"
            ),
        }

    def test_event_ingested_and_facet_values_are_not_saved(self):
        response = self.client.post(
            self.event_url,
            self.payload,
            format="json",
            HTTP_X_SDIX_ORGANIZATION_ID=str(self.org.pk),
        )
        self.assertEqual(response.status_code, 201)

        event = LineageEvent.objects.get(pk=response.data["event_id"])
        self.assertEqual(event.event_type, "COMPLETE")
        self.assertEqual(event.dataset_observations.count(), 2)

        summary = str(event.facets_summary)
        self.assertNotIn("must not persist", summary)
        self.assertNotIn("email", summary)
        self.assertIn("testFacet", summary)

    def test_oversized_json_is_rejected_before_serializer_validation(self):
        payload = {
            **self.payload,
            "oversized_field": "x" * settings.SDIX_MAX_JSON_BODY_BYTES,
        }
        response = self.client.post(
            self.event_url,
            payload,
            format="json",
            HTTP_X_SDIX_ORGANIZATION_ID=str(self.org.pk),
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(LineageEvent.objects.exists())

    def test_malformed_json_is_returned_as_a_client_error(self):
        response = self.client.generic(
            "POST",
            self.event_url,
            data=b'{"eventType":',
            content_type="application/json",
            HTTP_X_SDIX_ORGANIZATION_ID=str(self.org.pk),
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(LineageEvent.objects.exists())

    def test_duplicate_event_is_idempotent(self):
        first = self.client.post(
            self.event_url,
            self.payload,
            format="json",
            HTTP_X_SDIX_ORGANIZATION_ID=str(self.org.pk),
        )
        second = self.client.post(
            self.event_url,
            self.payload,
            format="json",
            HTTP_X_SDIX_ORGANIZATION_ID=str(self.org.pk),
        )

        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 200)
        self.assertTrue(second.data["duplicate"])
        self.assertEqual(LineageEvent.objects.count(), 1)

    def test_multiple_same_dataset_observations_preserved(self):
        self.payload["inputs"] = [
            {"namespace": "same", "name": "table"},
            {"namespace": "same", "name": "table"},
        ]

        response = self.client.post(
            self.event_url,
            self.payload,
            format="json",
            HTTP_X_SDIX_ORGANIZATION_ID=str(self.org.pk),
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(
            LineageEventDataset.objects.filter(
                event_id=response.data["event_id"],
                direction="input",
            ).count(),
            2,
        )

    def test_endpoint_without_trailing_slash_supported(self):
        response = self.client.post(
            "/api/v1/lineage",
            self.payload,
            format="json",
            HTTP_X_SDIX_ORGANIZATION_ID=str(self.org.pk),
        )
        self.assertEqual(response.status_code, 201)

    def test_namespace_credentials_rejected(self):
        self.payload["inputs"] = [
            {
                "namespace": "postgres://user:secret@host/db",
                "name": "table",
            }
        ]

        response = self.client.post(
            self.event_url,
            self.payload,
            format="json",
            HTTP_X_SDIX_ORGANIZATION_ID=str(self.org.pk),
        )
        self.assertEqual(response.status_code, 400)

    def test_invalid_run_uuid_rejected(self):
        self.payload["run"]["runId"] = "not-a-uuid"

        response = self.client.post(
            self.event_url,
            self.payload,
            format="json",
            HTTP_X_SDIX_ORGANIZATION_ID=str(self.org.pk),
        )
        self.assertEqual(response.status_code, 400)

    def test_mapping_and_dataset_lineage_query(self):
        self.client.post(
            self.event_url,
            self.payload,
            format="json",
            HTTP_X_SDIX_ORGANIZATION_ID=str(self.org.pk),
        )

        mapping_url = (
            f"/api/v1/organizations/{self.org.pk}/lineage/"
            "dataset-mappings/"
        )
        mapped = self.client.post(
            mapping_url,
            {
                "namespace": "postgres://warehouse",
                "name": "clean.customers",
                "dataset": str(self.dataset.pk),
                "dataset_version": str(self.version.pk),
            },
            format="json",
        )

        self.assertEqual(mapped.status_code, 201)
        self.assertEqual(LineageMappingHistory.objects.count(), 1)

        query = self.client.get(
            f"/api/v1/datasets/{self.dataset.pk}/lineage/"
        )
        self.assertEqual(query.status_code, 200)
        self.assertEqual(len(query.data["nodes"]), 1)
        self.assertEqual(
            query.data["nodes"][0]["observations"][0]["direction"],
            "output",
        )

    def test_event_history_list(self):
        self.client.post(
            self.event_url,
            self.payload,
            format="json",
            HTTP_X_SDIX_ORGANIZATION_ID=str(self.org.pk),
        )

        response = self.client.get(
            f"/api/v1/organizations/{self.org.pk}/lineage/events/"
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)

    def test_api_key_cannot_read_other_tenant_lineage(self):
        other = Organization.objects.create(
            name="Other",
            slug="lineage-other",
        )
        Membership.objects.create(
            organization=other,
            user=self.user,
            role="owner",
        )
        foreign = Dataset.objects.create(
            organization=other,
            name="Secret dataset",
            created_by=self.user,
        )

        _, token = create_api_key(
            organization=self.org,
            user=self.user,
            name="lineage key",
            scopes=["lineage.read"],
        )

        self.client.force_authenticate(None)
        response = self.client.get(
            f"/api/v1/datasets/{foreign.pk}/lineage/",
            HTTP_AUTHORIZATION=f"Bearer {token}",
        )

        self.assertEqual(response.status_code, 404)

    def test_api_key_cannot_map_foreign_dataset(self):
        other = Organization.objects.create(
            name="Foreign Mapping Org",
            slug="foreign-mapping-org",
        )
        Membership.objects.create(
            organization=other,
            user=self.user,
            role="owner",
        )
        foreign_dataset = Dataset.objects.create(
            organization=other,
            name="Foreign dataset",
            created_by=self.user,
        )
        foreign_version = DatasetVersion.objects.create(
            dataset=foreign_dataset,
            version_number=1,
            created_by=self.user,
        )

        _, token = create_api_key(
            organization=self.org,
            user=self.user,
            name="Lineage mapping key",
            scopes=["lineage.map"],
        )

        self.client.force_authenticate(None)
        mapping_url = (
            f"/api/v1/organizations/{self.org.pk}/lineage/"
            "dataset-mappings/"
        )

        response = self.client.post(
            mapping_url,
            {
                "namespace": "postgres://foreign",
                "name": "foreign.table",
                "dataset": str(foreign_dataset.pk),
                "dataset_version": str(foreign_version.pk),
            },
            format="json",
            HTTP_AUTHORIZATION=f"Bearer {token}",
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(LineageMappingHistory.objects.count(), 0)


class LineageCoverageTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="coverage-owner",
            password="Strong-password-123",
        )
        self.org = Organization.objects.create(
            name="Coverage Org",
            slug="coverage-org",
        )
        Membership.objects.create(
            organization=self.org,
            user=self.user,
            role="owner",
        )
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.url = (
            f"/api/v1/organizations/{self.org.pk}/lineage/coverage/"
        )

    def test_report_flags_unmapped_dataset_and_incomplete_run(self):
        node = LineageDatasetNode.objects.create(
            organization=self.org,
            namespace="warehouse://",
            name="unmapped",
        )
        event = LineageEvent.objects.create(
            organization=self.org,
            run_id=uuid.uuid4(),
            job_namespace="demo",
            job_name="incomplete",
            event_type="RUNNING",
            event_time="2026-11-27T10:00:00Z",
            event_hash=uuid.uuid4().hex,
            created_by=self.user,
        )
        LineageEventDataset.objects.create(
            event=event,
            node=node,
            direction="input",
            ordinal=0,
        )

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.data["coverage"]["unmapped_nodes"],
            1,
        )
        self.assertEqual(len(response.data["unlinked_datasets"]), 1)

        issues = response.data["incomplete_pipeline_runs"][0]["issues"]
        self.assertIn("missing_start", issues)
        self.assertIn("missing_terminal_event", issues)
        self.assertIn("no_output_datasets", issues)

    def test_api_key_cannot_read_another_organizations_lineage_reports(self):
        other = Organization.objects.create(
            name="Other Coverage Org",
            slug="other-coverage-org",
        )
        Membership.objects.create(
            organization=other,
            user=self.user,
            role="owner",
        )

        _, token = create_api_key(
            organization=self.org,
            user=self.user,
            name="Coverage read key",
            scopes=["lineage.read"],
        )

        self.client.force_authenticate(None)
        headers = {"HTTP_AUTHORIZATION": f"Bearer {token}"}

        endpoints = [
            f"/api/v1/organizations/{other.pk}/lineage/events/",
            f"/api/v1/organizations/{other.pk}/lineage/dataset-mappings/",
            f"/api/v1/organizations/{other.pk}/lineage/coverage/",
        ]

        for endpoint in endpoints:
            with self.subTest(endpoint=endpoint):
                response = self.client.get(endpoint, **headers)
                self.assertEqual(response.status_code, 404)
