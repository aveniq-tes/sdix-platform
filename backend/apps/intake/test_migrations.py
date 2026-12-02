from importlib import import_module
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.db import connection
from django.db.migrations.exceptions import IrreversibleError
from django.db.migrations.loader import MigrationLoader
from django.test import TestCase

from apps.datasets.models import Dataset, DatasetVersion
from apps.organizations.models import Membership, Organization
from .models import Artifact, ArtifactScanOutboxEvent


class IntakeOutboxBackfillMigrationTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="migration-owner", password="Strong-password-123"
        )
        organization = Organization.objects.create(
            name="Migration Lab", slug="migration-lab"
        )
        Membership.objects.create(
            organization=organization, user=self.user, role="owner"
        )
        dataset = Dataset.objects.create(
            organization=organization,
            name="Migration dataset",
            created_by=self.user,
        )
        self.version = DatasetVersion.objects.create(
            dataset=dataset,
            version_number=1,
            created_by=self.user,
        )

    def test_existing_quarantined_artifacts_are_backfilled_once(self):
        missing_event_artifact = self.create_artifact("legacy.csv")
        existing_event_artifact = self.create_artifact("existing.csv")
        failed_artifact = self.create_artifact("failed.csv")
        Artifact.objects.filter(pk=failed_artifact.pk).update(state=Artifact.State.FAILED)
        existing_event = ArtifactScanOutboxEvent.objects.create(
            artifact=existing_event_artifact
        )
        failed_event = ArtifactScanOutboxEvent.objects.create(
            artifact=failed_artifact,
            status=ArtifactScanOutboxEvent.Status.PENDING,
        )

        migration = import_module(
            "apps.intake.migrations.0005_intake_scan_outbox_reliability"
        )
        migration_apps = MigrationLoader(connection).project_state(
            [("intake", "0005_intake_scan_outbox_reliability")]
        ).apps
        schema_editor = SimpleNamespace(connection=connection)
        migration.backfill_quarantined_scan_events(migration_apps, schema_editor)
        migration.backfill_quarantined_scan_events(migration_apps, schema_editor)

        self.assertEqual(
            ArtifactScanOutboxEvent.objects.filter(
                artifact=missing_event_artifact
            ).count(),
            1,
        )
        self.assertEqual(
            ArtifactScanOutboxEvent.objects.filter(
                artifact=existing_event_artifact
            ).count(),
            1,
        )
        self.assertEqual(
            ArtifactScanOutboxEvent.objects.get(
                artifact=existing_event_artifact
            ).pk,
            existing_event.pk,
        )
        failed_event.refresh_from_db()
        self.assertEqual(failed_event.status, ArtifactScanOutboxEvent.Status.DEAD)
        self.assertEqual(
            failed_event.last_error, "failed_artifact_requires_operator"
        )
        with self.assertRaises(IrreversibleError):
            migration.prevent_unsafe_reverse(migration_apps, schema_editor)

    def create_artifact(self, filename):
        return Artifact.objects.create(
            dataset_version=self.version,
            file=f"pending/{filename}",
            original_filename=filename,
            detected_format="csv",
            checksum_sha256="a" * 64,
            byte_size=1,
            state=Artifact.State.QUARANTINED,
        )