from importlib import import_module
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.db import connection
from django.db.migrations.exceptions import IrreversibleError
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.loader import MigrationLoader
from django.test import TestCase, TransactionTestCase

from apps.audit.models import AuditEvent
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
            "apps.intake.migrations.0006_intake_scan_outbox_backfill"
        )
        migration_apps = MigrationLoader(connection).project_state(
            [("intake", "0006_intake_scan_outbox_backfill")]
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
        self.assertEqual(
            AuditEvent.objects.filter(
                target_type="artifact",
                target_id=str(failed_artifact.pk),
                event_type="artifact.scan.dead_lettered",
                metadata__outbox_event_id=str(failed_event.pk),
            ).count(),
            1,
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

class IntakeOutboxMigrationExecutorTests(TransactionTestCase):
    """Exercise the real 0004 -> 0005 database transition with historical models."""

    migrate_from = ("intake", "0004_artifact_scan_outbox")
    migrate_to = ("intake", "0006_intake_scan_outbox_backfill")

    def setUp(self):
        super().setUp()
        self.executor = MigrationLoader(connection)
        self.latest_targets = self.executor.graph.leaf_nodes()
        MigrationExecutor(connection).migrate([self.migrate_from])

        historical_apps = MigrationExecutor(connection).loader.project_state(
            [self.migrate_from]
        ).apps
        User = historical_apps.get_model("auth", "User")
        Organization = historical_apps.get_model("organizations", "Organization")
        Membership = historical_apps.get_model("organizations", "Membership")
        Dataset = historical_apps.get_model("datasets", "Dataset")
        DatasetVersion = historical_apps.get_model("datasets", "DatasetVersion")
        Artifact = historical_apps.get_model("intake", "Artifact")
        Event = historical_apps.get_model("intake", "ArtifactScanOutboxEvent")

        user = User.objects.create_user(
            username="migration-executor-owner", password="Strong-password-123"
        )
        organization = Organization.objects.create(
            name="Migration Executor Lab", slug="migration-executor-lab"
        )
        Membership.objects.create(
            organization=organization, user=user, role="owner"
        )
        dataset = Dataset.objects.create(
            organization=organization,
            name="Migration executor dataset",
            created_by=user,
        )
        version = DatasetVersion.objects.create(
            dataset=dataset,
            version_number=1,
            created_by=user,
        )
        self.quarantined_id = Artifact.objects.create(
            dataset_version=version,
            file="pending/executor-legacy.csv",
            original_filename="executor-legacy.csv",
            detected_format="csv",
            checksum_sha256="b" * 64,
            byte_size=1,
            state="quarantined",
        ).pk
        existing_id = Artifact.objects.create(
            dataset_version=version,
            file="pending/executor-existing.csv",
            original_filename="executor-existing.csv",
            detected_format="csv",
            checksum_sha256="c" * 64,
            byte_size=1,
            state="quarantined",
        ).pk
        self.existing_artifact_id = existing_id
        self.existing_event_id = Event.objects.create(
            artifact_id=existing_id,
            status="pending",
        ).pk

    def tearDown(self):
        MigrationExecutor(connection).migrate(self.latest_targets)
        super().tearDown()

    def test_populated_0004_database_upgrades_and_backfills_idempotently(self):
        MigrationExecutor(connection).migrate([self.migrate_to])
        current_apps = MigrationExecutor(connection).loader.project_state(
            [self.migrate_to]
        ).apps
        Event = current_apps.get_model("intake", "ArtifactScanOutboxEvent")

        self.assertEqual(
            Event.objects.filter(artifact_id=self.quarantined_id).count(), 1
        )
        self.assertEqual(
            Event.objects.get(artifact_id=self.existing_artifact_id).pk,
            self.existing_event_id,
        )
        self.assertEqual(
            Event.objects.filter(artifact_id=self.existing_artifact_id).count(), 1
        )
