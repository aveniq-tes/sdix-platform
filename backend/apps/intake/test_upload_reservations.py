from datetime import timedelta
from threading import Event, Thread
from unittest.mock import patch
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import close_old_connections
from django.test import TestCase, TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.audit.models import AuditEvent
from apps.datasets.models import Dataset, DatasetVersion
from apps.organizations.models import Membership, Organization

from .models import Artifact, ArtifactScanOutboxEvent
from .storage import quarantine_storage
from .upload_reservations import recover_stale_upload_reservations


User = get_user_model()


class FakeStorage:
    def __init__(self, *, exists=True, error=None):
        self.object_exists = exists
        self.error = error

    def exists(self, name):
        if self.error is not None:
            raise self.error
        return self.object_exists


class UploadReservationRecoveryTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="upload-reservation-owner",
            password="Strong-password-123",
        )
        self.organization = Organization.objects.create(
            name="Upload Reservation Lab",
            slug="upload-reservation-lab",
        )
        Membership.objects.create(
            organization=self.organization,
            user=self.user,
            role="owner",
        )
        self.dataset = Dataset.objects.create(
            organization=self.organization,
            name="Reserved uploads",
            created_by=self.user,
        )
        self.payload = b"reservation payload"
        import hashlib

        self.checksum = hashlib.sha256(self.payload).hexdigest()
        self.version = DatasetVersion.objects.create(
            dataset=self.dataset,
            version_number=1,
            created_by=self.user,
            checksum_sha256=self.checksum,
            byte_size=len(self.payload),
        )
        self.artifact = Artifact.objects.create(
            dataset_version=self.version,
            file="organizations/1/datasets/1/versions/1/reserved.txt",
            original_filename="reserved.txt",
            detected_format="text",
            checksum_sha256=self.checksum,
            byte_size=len(self.payload),
            state=Artifact.State.UPLOADING,
            upload_token=uuid4(),
            upload_lease_expires_at=timezone.now() - timedelta(minutes=1),
        )
        # Recovery tests below exercise the second, post-settlement verification
        # pass. A separate test covers the initial probe/defer pass.
        self.artifact.scan_details = {
            "upload_recovery_probe_at": (timezone.now() - timedelta(minutes=16)).isoformat()
        }
        self.artifact.save(update_fields=["scan_details"])
        self.file_field = Artifact._meta.get_field("file")

    def recover(self, storage, verification):
        with patch.object(self.file_field, "storage", storage), patch(
            "apps.intake.upload_reservations.verify_artifact_content",
            return_value=verification,
        ):
            return recover_stale_upload_reservations()

    def test_first_expired_lease_only_starts_settlement_probe(self):
        self.artifact.scan_details = {}
        self.artifact.save(update_fields=["scan_details"])
        old_token = self.artifact.upload_token
        file_storage = self.file_field.storage

        with patch.object(file_storage, "exists", side_effect=AssertionError(
            "Storage must not be inspected during the initial settlement window."
        )):
            result = recover_stale_upload_reservations()

        self.artifact.refresh_from_db()
        self.assertEqual(result["checked"], 0)
        self.assertEqual(result["deferred"], 1)
        self.assertEqual(self.artifact.state, Artifact.State.UPLOADING)
        self.assertNotEqual(self.artifact.upload_token, old_token)
        self.assertGreater(
            self.artifact.upload_lease_expires_at,
            timezone.now(),
        )
        self.assertIn("upload_recovery_probe_at", self.artifact.scan_details)
        self.assertFalse(
            ArtifactScanOutboxEvent.objects.filter(artifact=self.artifact).exists()
        )

    def test_valid_stored_object_is_finalized_and_queued_for_scanning(self):
        result = self.recover(
            FakeStorage(exists=True),
            (True, "verified", self.checksum, len(self.payload)),
        )

        self.artifact.refresh_from_db()
        self.assertEqual(result["checked"], 1)
        self.assertEqual(result["recovered"], 1)
        self.assertEqual(result["failed"], 0)
        self.assertEqual(self.artifact.state, Artifact.State.QUARANTINED)
        self.assertIsNone(self.artifact.upload_token)
        self.assertIsNone(self.artifact.upload_lease_expires_at)
        self.assertTrue(
            ArtifactScanOutboxEvent.objects.filter(artifact=self.artifact).exists()
        )
        self.assertTrue(
            AuditEvent.objects.filter(
                target_type="artifact",
                target_id=str(self.artifact.pk),
                event_type="dataset.artifact.quarantined",
                metadata__reason="stale_upload_recovered",
            ).exists()
        )

    def test_missing_object_fails_reservation_without_creating_scan_event(self):
        result = self.recover(
            FakeStorage(exists=False),
            (False, "object_missing", None, None),
        )

        self.artifact.refresh_from_db()
        self.assertEqual(result["failed"], 1)
        self.assertEqual(self.artifact.state, Artifact.State.FAILED)
        self.assertIsNone(self.artifact.upload_token)
        self.assertIsNone(self.artifact.upload_lease_expires_at)
        self.assertFalse(
            ArtifactScanOutboxEvent.objects.filter(artifact=self.artifact).exists()
        )
        self.assertTrue(
            AuditEvent.objects.filter(
                target_type="artifact",
                target_id=str(self.artifact.pk),
                event_type="dataset.artifact.upload_failed",
                metadata__reason="object_missing",
            ).exists()
        )

    def test_integrity_failure_is_not_promoted_into_quarantine(self):
        result = self.recover(
            FakeStorage(exists=True),
            (False, "checksum_mismatch", "0" * 64, len(self.payload)),
        )

        self.artifact.refresh_from_db()
        self.assertEqual(result["failed"], 1)
        self.assertEqual(self.artifact.state, Artifact.State.FAILED)
        self.assertFalse(
            ArtifactScanOutboxEvent.objects.filter(artifact=self.artifact).exists()
        )

    def test_transient_storage_error_defers_recovery_and_keeps_reservation(self):
        old_token = self.artifact.upload_token
        old_expiry = self.artifact.upload_lease_expires_at
        result = self.recover(
            FakeStorage(error=OSError("temporary storage outage")),
            (False, "storage_unavailable", None, None),
        )

        self.artifact.refresh_from_db()
        self.assertEqual(result["deferred"], 1)
        self.assertEqual(self.artifact.state, Artifact.State.UPLOADING)
        self.assertNotEqual(self.artifact.upload_token, old_token)
        self.assertGreater(self.artifact.upload_lease_expires_at, old_expiry)
        self.assertFalse(
            ArtifactScanOutboxEvent.objects.filter(artifact=self.artifact).exists()
        )

    def test_integrity_failed_upload_is_not_retried_by_manual_scanner(self):
        self.recover(
            FakeStorage(exists=True),
            (False, "checksum_mismatch", "0" * 64, len(self.payload)),
        )

        from .management.commands.scan_quarantine import process_artifact

        class ScannerMustNotRun:
            called = False

            def scan_stream(self, source, max_bytes):
                self.called = True
                raise AssertionError("An upload-integrity failure must not be scanned.")

            def version(self):
                return "unused"

        scanner = ScannerMustNotRun()
        result = process_artifact(
            self.artifact.pk,
            scanner=scanner,
            retry_failed=True,
        )

        self.assertEqual(result, Artifact.State.FAILED)
        self.assertFalse(scanner.called)

    def test_unexpired_upload_lease_is_not_recovered(self):
        self.artifact.upload_lease_expires_at = timezone.now() + timedelta(hours=1)
        self.artifact.save(update_fields=["upload_lease_expires_at"])

        result = recover_stale_upload_reservations()

        self.assertEqual(result["checked"], 0)
        self.assertEqual(result["recovered"], 0)
        self.assertEqual(result["failed"], 0)
        self.assertEqual(result["deferred"], 0)


class UploadReservationRequestTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="upload-request-owner",
            password="Strong-password-123",
        )
        organization = Organization.objects.create(
            name="Upload Request Lab",
            slug="upload-request-lab",
        )
        Membership.objects.create(
            organization=organization,
            user=self.user,
            role="owner",
        )
        self.dataset = Dataset.objects.create(
            organization=organization,
            name="Request reservation dataset",
            created_by=self.user,
        )
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def test_storage_failure_leaves_an_expired_durable_reservation(self):
        self.client.raise_request_exception = False
        with patch(
            "apps.intake.views.quarantine_storage.save",
            side_effect=OSError("simulated object-store failure"),
        ):
            response = self.client.post(
                f"/api/v1/datasets/{self.dataset.pk}/uploads/",
                {"file": SimpleUploadedFile("sample.txt", b"sample content")},
                format="multipart",
            )

        self.assertEqual(response.status_code, 500)
        artifact = Artifact.objects.get(
            dataset_version__dataset=self.dataset,
            state=Artifact.State.UPLOADING,
        )
        self.assertTrue(artifact.file.name.startswith("organizations/"))
        self.assertIsNotNone(artifact.upload_token)
        self.assertLessEqual(artifact.upload_lease_expires_at, timezone.now())
        self.assertFalse(
            ArtifactScanOutboxEvent.objects.filter(artifact=artifact).exists()
        )


class UploadReservationCommitBoundaryTests(TransactionTestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="upload-commit-owner",
            password="Strong-password-123",
        )
        organization = Organization.objects.create(
            name="Upload Commit Lab",
            slug="upload-commit-lab",
        )
        Membership.objects.create(
            organization=organization,
            user=self.user,
            role="owner",
        )
        self.dataset = Dataset.objects.create(
            organization=organization,
            name="Commit boundary dataset",
            created_by=self.user,
        )
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def test_reservation_is_committed_before_object_storage_write(self):
        observed = []
        observer_finished = Event()
        original_save = quarantine_storage.save

        def inspect_from_another_connection(name, content, max_length=None):
            def observe():
                close_old_connections()
                try:
                    observed.append(
                        Artifact.objects.filter(file=name).values(
                            "state", "upload_token", "upload_lease_expires_at"
                        ).first()
                    )
                except Exception as exc:
                    observed.append(exc)
                finally:
                    close_old_connections()
                    observer_finished.set()

            observer = Thread(target=observe)
            observer.start()
            if not observer_finished.wait(timeout=10):
                raise AssertionError(
                    "The upload reservation was not committed before storage I/O."
                )
            observer.join(timeout=5)
            self.assertFalse(observer.is_alive())
            self.assertEqual(len(observed), 1)
            self.assertIsInstance(observed[0], dict)
            self.assertEqual(observed[0]["state"], Artifact.State.UPLOADING)
            self.assertIsNotNone(observed[0]["upload_token"])
            self.assertIsNotNone(observed[0]["upload_lease_expires_at"])
            content.seek(0)
            return original_save(name, content, max_length=max_length)

        with patch(
            "apps.intake.views.quarantine_storage.save",
            side_effect=inspect_from_another_connection,
        ):
            response = self.client.post(
                f"/api/v1/datasets/{self.dataset.pk}/uploads/",
                {"file": SimpleUploadedFile("commit-check.txt", b"reservation visible")},
                format="multipart",
            )

        self.assertEqual(response.status_code, 201)
        artifact = Artifact.objects.get(pk=response.data["artifact_id"])
        self.assertEqual(artifact.state, Artifact.State.QUARANTINED)
        self.addCleanup(artifact.file.storage.delete, artifact.file.name)
        self.assertTrue(
            ArtifactScanOutboxEvent.objects.filter(artifact=artifact).exists()
        )


class UploadReservationTaskRoutingTests(TestCase):
    def test_recovery_task_is_scheduled_on_the_consumed_operations_queue(self):
        task_name = "sdix.intake.recover_upload_reservations"
        schedule = settings.CELERY_BEAT_SCHEDULE[
            "recover-stale-intake-upload-reservations-every-minute"
        ]

        self.assertEqual(schedule["task"], task_name)
        self.assertEqual(settings.CELERY_TASK_ROUTES[task_name]["queue"], "inspections")



class UploadReservationConcurrencyTests(TransactionTestCase):
    """PostgreSQL transaction tests for competing upload-recovery workers."""

    reset_sequences = True

    def setUp(self):
        import hashlib

        self.user = User.objects.create_user(
            username="upload-concurrency-owner",
            password="Strong-password-123",
        )
        organization = Organization.objects.create(
            name="Upload Concurrency Lab",
            slug="upload-concurrency-lab",
        )
        Membership.objects.create(
            organization=organization,
            user=self.user,
            role="owner",
        )
        dataset = Dataset.objects.create(
            organization=organization,
            name="Concurrent recovery dataset",
            created_by=self.user,
        )
        self.payload = b"concurrent reservation payload"
        checksum = hashlib.sha256(self.payload).hexdigest()
        version = DatasetVersion.objects.create(
            dataset=dataset,
            version_number=1,
            created_by=self.user,
            checksum_sha256=checksum,
            byte_size=len(self.payload),
        )
        self.artifact = Artifact.objects.create(
            dataset_version=version,
            file="organizations/1/datasets/1/versions/1/concurrent.txt",
            original_filename="concurrent.txt",
            detected_format="text",
            checksum_sha256=checksum,
            byte_size=len(self.payload),
            state=Artifact.State.UPLOADING,
            upload_token=uuid4(),
            upload_lease_expires_at=timezone.now() - timedelta(minutes=1),
            scan_details={
                "upload_recovery_probe_at": (
                    timezone.now() - timedelta(minutes=16)
                ).isoformat()
            },
        )
        self.file_field = Artifact._meta.get_field("file")

    def test_only_one_worker_claims_and_finalizes_the_same_expired_reservation(self):
        from threading import Barrier, current_thread, Lock

        from django.db import connection

        if connection.vendor != "postgresql":
            self.skipTest("This row-locking test requires PostgreSQL.")

        worker_barrier = Barrier(3)
        storage_inspection_started = Event()
        release_storage_inspection = Event()
        worker_names = [
            "upload-recovery-worker-1",
            "upload-recovery-worker-2",
        ]
        worker_done = {name: Event() for name in worker_names}
        storage_lock = Lock()
        storage_calls = []
        storage_owner = []
        results = []
        errors = []

        class BlockingStorage:
            def exists(inner_self, name):
                with storage_lock:
                    storage_calls.append(name)
                    if len(storage_calls) == 1:
                        storage_owner.append(current_thread().name)
                        storage_inspection_started.set()
                        if not release_storage_inspection.wait(timeout=20):
                            raise AssertionError(
                                "Timed out waiting to release storage inspection."
                            )
                    else:
                        raise AssertionError(
                            "A competing worker inspected the same reservation."
                        )
                return True

        def run_worker():
            close_old_connections()
            try:
                worker_barrier.wait(timeout=10)
                result = recover_stale_upload_reservations(batch_size=10)
                results.append(result)
            except Exception as exc:
                errors.append(exc)
            finally:
                worker_done[current_thread().name].set()
                close_old_connections()

        workers = [
            Thread(target=run_worker, name=worker_names[0]),
            Thread(target=run_worker, name=worker_names[1]),
        ]

        with patch.object(self.file_field, "storage", BlockingStorage()), patch(
            "apps.intake.upload_reservations.verify_artifact_content",
            return_value=(
                True,
                "verified",
                self.artifact.checksum_sha256,
                self.artifact.byte_size,
            ),
        ):
            for worker in workers:
                worker.start()

            worker_barrier.wait(timeout=10)
            self.assertTrue(
                storage_inspection_started.wait(timeout=10),
                "Neither worker reached storage inspection.",
            )
            owner_name = storage_owner[0]
            competing_worker = next(
                name for name in worker_names if name != owner_name
            )
            self.assertTrue(
                worker_done[competing_worker].wait(timeout=10),
                "The competing worker did not finish while the first was paused.",
            )
            release_storage_inspection.set()

            for worker in workers:
                worker.join(timeout=20)
                self.assertFalse(worker.is_alive(), "Recovery worker did not finish.")

        if errors:
            raise errors[0]

        self.artifact.refresh_from_db()
        self.assertEqual(len(results), 2)
        self.assertEqual(len(storage_calls), 1)
        self.assertEqual(sum(item["recovered"] for item in results), 1)
        self.assertEqual(self.artifact.state, Artifact.State.QUARANTINED)
        self.assertEqual(
            ArtifactScanOutboxEvent.objects.filter(artifact=self.artifact).count(),
            1,
        )

    def test_worker_with_stale_recovery_token_cannot_finalize(self):
        from django.db import connection

        if connection.vendor != "postgresql":
            self.skipTest("This fencing test is part of the PostgreSQL test suite.")

        replacement_token = uuid4()

        def take_over_during_verification(*args, **kwargs):
            updated = Artifact.objects.filter(
                pk=self.artifact.pk,
                state=Artifact.State.UPLOADING,
            ).update(
                upload_token=replacement_token,
                upload_lease_expires_at=timezone.now() + timedelta(minutes=15),
            )
            self.assertEqual(updated, 1)
            return (
                True,
                "verified",
                self.artifact.checksum_sha256,
                self.artifact.byte_size,
            )

        with patch.object(self.file_field, "storage", FakeStorage(exists=True)), patch(
            "apps.intake.upload_reservations.verify_artifact_content",
            side_effect=take_over_during_verification,
        ):
            result = recover_stale_upload_reservations()

        self.artifact.refresh_from_db()
        self.assertEqual(result["checked"], 1)
        self.assertEqual(result["recovered"], 0)
        self.assertEqual(result["skipped"], 1)
        self.assertEqual(self.artifact.state, Artifact.State.UPLOADING)
        self.assertEqual(self.artifact.upload_token, replacement_token)
        self.assertFalse(
            ArtifactScanOutboxEvent.objects.filter(artifact=self.artifact).exists()
        )
