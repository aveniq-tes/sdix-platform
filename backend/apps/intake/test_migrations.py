from importlib import import_module
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from django.contrib.auth import get_user_model
from django.db import connection, connections
from django.db.migrations.exceptions import IrreversibleError
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.loader import MigrationLoader
from django.test import TestCase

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

class IntakeOutboxMigrationExecutorTests(unittest.TestCase):
    """Exercise a populated 0004 -> 0006 upgrade on an isolated SQLite database."""

    migrate_from = ("intake", "0004_artifact_scan_outbox")
    migrate_to = ("intake", "0006_intake_scan_outbox_backfill")

    def setUp(self):
        super().setUp()
        self.alias = "intake_migration_executor_test"
        self.tempdir = tempfile.TemporaryDirectory()
        connections.databases[self.alias] = {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": str(Path(self.tempdir.name) / "migration.sqlite3"),
            "USER": "",
            "PASSWORD": "",
            "HOST": "",
            "PORT": "",
            "OPTIONS": {},
            "TIME_ZONE": None,
            "CONN_HEALTH_CHECKS": False,
            "CONN_MAX_AGE": 0,
            "AUTOCOMMIT": True,
            "ATOMIC_REQUESTS": False,
            "TEST": {
                "CHARSET": None,
                "COLLATION": None,
                "MIGRATE": True,
                "MIRROR": None,
                "NAME": None,
            },
        }
        self.addCleanup(self.cleanup_database)

        migration_connection = connections[self.alias]
        executor = MigrationExecutor(migration_connection)
        executor.migrate([self.migrate_from])
        historical_apps = executor.loader.project_state([self.migrate_from]).apps

        User = historical_apps.get_model("auth", "User")
        Organization = historical_apps.get_model("organizations", "Organization")
        Membership = historical_apps.get_model("organizations", "Membership")
        Dataset = historical_apps.get_model("datasets", "Dataset")
        DatasetVersion = historical_apps.get_model("datasets", "DatasetVersion")
        Artifact = historical_apps.get_model("intake", "Artifact")
        Event = historical_apps.get_model("intake", "ArtifactScanOutboxEvent")

        user = User.objects.db_manager(self.alias).create_user(
            username="migration-executor-owner", password="Strong-password-123"
        )
        organization = Organization.objects.using(self.alias).create(
            name="Migration Executor Lab", slug="migration-executor-lab"
        )
        Membership.objects.using(self.alias).create(
            organization=organization, user=user, role="owner"
        )
        dataset = Dataset.objects.using(self.alias).create(
            organization=organization,
            name="Migration executor dataset",
            created_by=user,
        )
        version = DatasetVersion.objects.using(self.alias).create(
            dataset=dataset,
            version_number=1,
            created_by=user,
        )
        self.quarantined_id = Artifact.objects.using(self.alias).create(
            dataset_version=version,
            file="pending/executor-legacy.csv",
            original_filename="executor-legacy.csv",
            detected_format="csv",
            checksum_sha256="b" * 64,
            byte_size=1,
            state="quarantined",
        ).pk
        existing_id = Artifact.objects.using(self.alias).create(
            dataset_version=version,
            file="pending/executor-existing.csv",
            original_filename="executor-existing.csv",
            detected_format="csv",
            checksum_sha256="c" * 64,
            byte_size=1,
            state="quarantined",
        ).pk
        self.existing_artifact_id = existing_id
        self.existing_event_id = Event.objects.using(self.alias).create(
            artifact_id=existing_id,
            status="pending",
        ).pk
        failed_id = Artifact.objects.using(self.alias).create(
            dataset_version=version,
            file="pending/executor-failed.csv",
            original_filename="executor-failed.csv",
            detected_format="csv",
            checksum_sha256="d" * 64,
            byte_size=1,
            state="failed",
        ).pk
        self.failed_event_id = Event.objects.using(self.alias).create(
            artifact_id=failed_id,
            status="pending",
        ).pk
        self.failed_artifact_id = failed_id

    def cleanup_database(self):
        if self.alias in connections.databases:
            connections[self.alias].close()
            del connections.databases[self.alias]
        self.tempdir.cleanup()

    def test_populated_0004_database_upgrades_and_backfills_idempotently(self):
        migration_connection = connections[self.alias]
        MigrationExecutor(migration_connection).migrate([self.migrate_to])
        current_apps = MigrationExecutor(migration_connection).loader.project_state(
            [self.migrate_to]
        ).apps
        Event = current_apps.get_model("intake", "ArtifactScanOutboxEvent")
        AuditEventModel = current_apps.get_model("audit", "AuditEvent")

        self.assertEqual(
            Event.objects.using(self.alias).filter(
                artifact_id=self.quarantined_id
            ).count(),
            1,
        )
        self.assertEqual(
            Event.objects.using(self.alias).get(
                artifact_id=self.existing_artifact_id
            ).pk,
            self.existing_event_id,
        )
        self.assertEqual(
            Event.objects.using(self.alias).filter(
                artifact_id=self.existing_artifact_id
            ).count(),
            1,
        )
        failed_event = Event.objects.using(self.alias).get(pk=self.failed_event_id)
        self.assertEqual(failed_event.status, "dead")
        self.assertTrue(
            AuditEventModel.objects.using(self.alias).filter(
                target_type="artifact",
                target_id=str(self.failed_artifact_id),
                event_type="artifact.scan.dead_lettered",
                metadata__outbox_event_id=str(self.failed_event_id),
            ).exists()
        )



class UploadReservationRollbackGuardTests(TestCase):
    def setUp(self):
        self.guard = import_module(
            "apps.intake.migrations.0008_guard_upload_reservation_rollback"
        ).prevent_rollback_with_active_uploads

    def make_migration_context(self, *, active_uploads):
        manager = Mock()
        manager.using.return_value.filter.return_value.exists.return_value = (
            active_uploads
        )
        artifact_model = SimpleNamespace(objects=manager)
        apps = Mock()
        apps.get_model.return_value = artifact_model
        schema_editor = SimpleNamespace(
            connection=SimpleNamespace(alias="default")
        )
        return apps, schema_editor, manager

    def test_rollback_is_allowed_when_no_upload_reservations_are_active(self):
        apps, schema_editor, manager = self.make_migration_context(
            active_uploads=False
        )

        self.guard(apps, schema_editor)

        apps.get_model.assert_called_once_with("intake", "Artifact")
        manager.using.assert_called_once_with("default")
        manager.using.return_value.filter.assert_called_once_with(
            state="uploading"
        )

    def test_rollback_is_blocked_while_upload_reservations_are_active(self):
        apps, schema_editor, _manager = self.make_migration_context(
            active_uploads=True
        )

        with self.assertRaisesMessage(
            IrreversibleError, "UPLOADING artifacts exist"
        ):
            self.guard(apps, schema_editor)
