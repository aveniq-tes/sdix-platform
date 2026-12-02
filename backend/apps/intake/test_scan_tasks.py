from datetime import timedelta
from threading import Event, Thread
from unittest import skipUnless
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import close_old_connections, connection
from django.test import TestCase, TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.audit.models import AuditEvent
from apps.datasets.models import Dataset
from apps.organizations.models import Membership, Organization
from .models import Artifact, ArtifactScanOutboxEvent
from .tasks import (
    dispatch_quarantine_scan_outbox_task,
    scan_quarantine_artifact_task,
)
from .management.commands.scan_quarantine import (
    process_artifact,
    recover_stale_scans,
)

User = get_user_model()


class QuarantineScanOutboxTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="scan-outbox-owner",
            password="Strong-password-123",
        )
        self.organization = Organization.objects.create(
            name="Scan Outbox Lab",
            slug="scan-outbox-lab",
        )
        Membership.objects.create(
            organization=self.organization,
            user=self.user,
            role="owner",
        )
        self.dataset = Dataset.objects.create(
            organization=self.organization,
            name="Scan queue dataset",
            created_by=self.user,
        )
        client = APIClient()
        client.force_authenticate(self.user)
        response = client.post(
            f"/api/v1/datasets/{self.dataset.pk}/uploads/",
            {"file": SimpleUploadedFile("sample.csv", b"name,value\nalpha,1\n")},
            format="multipart",
        )
        self.assertEqual(response.status_code, 201)
        self.artifact = Artifact.objects.get(pk=response.data["artifact_id"])
        self.event = ArtifactScanOutboxEvent.objects.get(artifact=self.artifact)
        self.addCleanup(self.artifact.file.storage.delete, self.artifact.file.name)

    def publish_event(self):
        with patch("apps.intake.tasks.scan_quarantine_artifact_task.apply_async"):
            dispatch_quarantine_scan_outbox_task()
        self.event.refresh_from_db()
        return self.event

    def test_upload_creates_pending_scan_event(self):
        self.assertEqual(self.artifact.state, Artifact.State.QUARANTINED)
        self.assertEqual(self.event.status, ArtifactScanOutboxEvent.Status.PENDING)
        self.assertEqual(self.event.attempts, 0)

    def test_dispatch_publishes_to_dedicated_scanning_queue(self):
        with patch("apps.intake.tasks.scan_quarantine_artifact_task.apply_async") as publish:
            result = dispatch_quarantine_scan_outbox_task()

        self.event.refresh_from_db()
        self.assertEqual(result, {"published": 1, "retried": 0, "dead": 0})
        self.assertEqual(self.event.status, ArtifactScanOutboxEvent.Status.PUBLISHED)
        self.assertIsNotNone(self.event.published_at)
        self.assertGreater(self.event.lease_expires_at, timezone.now())
        self.assertIsNotNone(self.event.lease_token)
        self.assertIsNone(self.event.worker_started_at)
        publish.assert_called_once_with(
            args=[str(self.artifact.pk), str(self.event.pk), str(self.event.lease_token)],
            queue="scanning",
            task_id=f"artifact-scan-outbox-{self.event.pk}-{self.event.lease_token.hex}",
        )

    def test_broker_failure_is_retried_without_leaking_exception_text(self):
        with patch(
            "apps.intake.tasks.scan_quarantine_artifact_task.apply_async",
            side_effect=RuntimeError("sensitive broker detail"),
        ):
            result = dispatch_quarantine_scan_outbox_task()

        self.event.refresh_from_db()
        self.assertEqual(result, {"published": 0, "retried": 1, "dead": 0})
        self.assertEqual(self.event.attempts, 1)
        self.assertEqual(self.event.last_error, "broker_dispatch_failed")
        self.assertGreater(self.event.next_attempt_at, timezone.now())
        self.assertIsNone(self.event.lease_token)
        self.assertEqual(self.event.worker_attempts, 0)

    def test_broker_retry_exhaustion_dead_letters_the_event(self):
        self.event.attempts = 11
        self.event.save(update_fields=["attempts"])
        with patch(
            "apps.intake.tasks.scan_quarantine_artifact_task.apply_async",
            side_effect=RuntimeError("private broker detail"),
        ):
            result = dispatch_quarantine_scan_outbox_task()

        self.event.refresh_from_db()
        self.assertEqual(result, {"published": 0, "retried": 0, "dead": 1})
        self.assertEqual(self.event.attempts, 12)
        self.assertEqual(self.event.status, ArtifactScanOutboxEvent.Status.DEAD)
        self.assertEqual(self.event.last_error, "broker_dispatch_failed")

    def test_scan_task_passes_delivery_fencing_data_to_scanner(self):
        from uuid import uuid4

        token = uuid4()
        with patch(
            "apps.intake.tasks.process_artifact",
            return_value=Artifact.State.CLEAN,
        ) as process:
            result = scan_quarantine_artifact_task.run(
                str(self.artifact.pk), str(self.event.pk), str(token)
            )

        self.assertEqual(result, Artifact.State.CLEAN)
        process.assert_called_once_with(
            str(self.artifact.pk), event_id=str(self.event.pk), lease_token=str(token)
        )

    def test_successful_scan_completes_the_outbox_event(self):
        self.publish_event()
        with patch(
            "apps.intake.management.commands.scan_quarantine.ClamAVScanner",
            return_value=FakeScanner(),
        ):
            result = scan_quarantine_artifact_task.run(
                str(self.artifact.pk), str(self.event.pk), str(self.event.lease_token)
            )

        self.artifact.refresh_from_db()
        self.event.refresh_from_db()
        self.assertEqual(result, Artifact.State.CLEAN)
        self.assertEqual(self.artifact.state, Artifact.State.CLEAN)
        self.assertEqual(self.event.status, ArtifactScanOutboxEvent.Status.COMPLETED)
        self.assertIsNone(self.event.lease_token)

    def test_duplicate_delivery_does_not_scan_twice(self):
        self.publish_event()
        scanner = FakeScanner()
        with patch(
            "apps.intake.management.commands.scan_quarantine.ClamAVScanner",
            return_value=scanner,
        ):
            args = (str(self.artifact.pk), str(self.event.pk), str(self.event.lease_token))
            scan_quarantine_artifact_task.run(*args)
            second_result = scan_quarantine_artifact_task.run(*args)

        self.assertEqual(second_result, Artifact.State.CLEAN)
        self.assertEqual(scanner.scan_count, 1)

    def test_scanner_failure_retries_under_the_explicit_bounded_policy(self):
        self.publish_event()
        with patch(
            "apps.intake.management.commands.scan_quarantine.ClamAVScanner",
            return_value=UnavailableScanner(),
        ):
            result = scan_quarantine_artifact_task.run(
                str(self.artifact.pk), str(self.event.pk), str(self.event.lease_token)
            )

        self.artifact.refresh_from_db()
        self.event.refresh_from_db()
        self.assertEqual(result, Artifact.State.FAILED)
        self.assertEqual(self.artifact.state, Artifact.State.FAILED)
        self.assertEqual(self.event.status, ArtifactScanOutboxEvent.Status.PENDING)
        self.assertEqual(self.event.worker_attempts, 1)
        self.assertEqual(self.event.last_error, "scan_execution_failed")

    def test_failed_scan_can_complete_on_the_next_bounded_attempt(self):
        self.publish_event()
        with patch(
            "apps.intake.management.commands.scan_quarantine.ClamAVScanner",
            return_value=UnavailableScanner(),
        ):
            scan_quarantine_artifact_task.run(
                str(self.artifact.pk), str(self.event.pk), str(self.event.lease_token)
            )

        ArtifactScanOutboxEvent.objects.filter(pk=self.event.pk).update(
            next_attempt_at=timezone.now()
        )
        self.publish_event()
        with patch(
            "apps.intake.management.commands.scan_quarantine.ClamAVScanner",
            return_value=FakeScanner(),
        ):
            result = scan_quarantine_artifact_task.run(
                str(self.artifact.pk), str(self.event.pk), str(self.event.lease_token)
            )

        self.artifact.refresh_from_db()
        self.event.refresh_from_db()
        self.assertEqual(result, Artifact.State.CLEAN)
        self.assertEqual(self.artifact.state, Artifact.State.CLEAN)
        self.assertEqual(self.event.status, ArtifactScanOutboxEvent.Status.COMPLETED)
        self.assertEqual(self.event.worker_attempts, 2)

    def test_worker_attempt_exhaustion_dead_letters_without_clearing_quarantine(self):
        self.event.worker_attempts = 2
        self.event.save(update_fields=["worker_attempts"])
        self.publish_event()
        with patch(
            "apps.intake.management.commands.scan_quarantine.ClamAVScanner",
            return_value=UnavailableScanner(),
        ):
            result = scan_quarantine_artifact_task.run(
                str(self.artifact.pk), str(self.event.pk), str(self.event.lease_token)
            )

        self.artifact.refresh_from_db()
        self.event.refresh_from_db()
        self.assertEqual(result, Artifact.State.FAILED)
        self.assertEqual(self.artifact.state, Artifact.State.FAILED)
        self.assertEqual(self.event.status, ArtifactScanOutboxEvent.Status.DEAD)
        self.assertEqual(self.event.worker_attempts, 3)
        self.assertTrue(
            AuditEvent.objects.filter(
                target_type="artifact",
                target_id=str(self.artifact.pk),
                event_type="artifact.scan.dead_lettered",
                metadata__reason="scan_attempts_exhausted",
            ).exists()
        )

    def test_expired_published_event_that_never_started_is_requeued(self):
        self.event.status = ArtifactScanOutboxEvent.Status.PUBLISHED
        self.event.published_at = timezone.now() - timedelta(minutes=10)
        self.event.lease_token = uuid4()
        self.event.lease_expires_at = timezone.now() - timedelta(seconds=1)
        self.event.save(
            update_fields=["status", "published_at", "lease_token", "lease_expires_at"]
        )

        recovered = recover_stale_scans()

        self.artifact.refresh_from_db()
        self.event.refresh_from_db()
        self.assertEqual(recovered, 1)
        self.assertEqual(self.artifact.state, Artifact.State.QUARANTINED)
        self.assertEqual(self.event.status, ArtifactScanOutboxEvent.Status.PENDING)
        self.assertEqual(self.event.delivery_attempts, 1)
        self.assertIsNone(self.event.lease_token)

    def test_never_started_delivery_attempts_are_bounded(self):
        self.event.status = ArtifactScanOutboxEvent.Status.PUBLISHED
        self.event.delivery_attempts = 2
        self.event.lease_token = uuid4()
        self.event.lease_expires_at = timezone.now() - timedelta(seconds=1)
        self.event.save(
            update_fields=["status", "delivery_attempts", "lease_token", "lease_expires_at"]
        )

        recover_stale_scans()

        self.artifact.refresh_from_db()
        self.event.refresh_from_db()
        self.assertEqual(self.artifact.state, Artifact.State.QUARANTINED)
        self.assertEqual(self.event.status, ArtifactScanOutboxEvent.Status.DEAD)
        self.assertEqual(self.event.delivery_attempts, 3)
        self.assertTrue(
            AuditEvent.objects.filter(
                target_type="artifact",
                target_id=str(self.artifact.pk),
                event_type="artifact.scan.dead_lettered",
                metadata__reason="worker_start_attempts_exhausted",
            ).exists()
        )

    def test_stale_worker_cannot_overwrite_a_recovered_scan(self):
        self.publish_event()
        token = str(self.event.lease_token)

        class RecoveringScanner:
            def scan_stream(inner_self, source, max_bytes):
                ArtifactScanOutboxEvent.objects.filter(pk=self.event.pk).update(
                    lease_expires_at=timezone.now() - timedelta(seconds=1)
                )
                recover_stale_scans()
                return {"result": "clean", "response": "stream: OK", "bytes_scanned": 1}

            def version(inner_self):
                return "ClamAV test build"

        result = process_artifact(
            self.artifact.pk,
            scanner=RecoveringScanner(),
            event_id=self.event.pk,
            lease_token=token,
        )

        self.artifact.refresh_from_db()
        self.event.refresh_from_db()
        self.assertEqual(result, Artifact.State.FAILED)
        self.assertEqual(self.artifact.state, Artifact.State.FAILED)
        self.assertEqual(self.event.status, ArtifactScanOutboxEvent.Status.PENDING)


    def test_orphaned_legacy_scanning_artifact_is_recovered_and_audited(self):
        self.event.delete()
        Artifact.objects.filter(pk=self.artifact.pk).update(
            state=Artifact.State.SCANNING,
            updated_at=timezone.now() - timedelta(minutes=20),
        )

        recovered = recover_stale_scans(stale_minutes=15)

        self.artifact.refresh_from_db()
        event = ArtifactScanOutboxEvent.objects.get(artifact=self.artifact)
        self.assertEqual(recovered, 1)
        self.assertEqual(self.artifact.state, Artifact.State.FAILED)
        self.assertEqual(event.status, ArtifactScanOutboxEvent.Status.PENDING)
        self.assertEqual(event.worker_attempts, 1)
        self.assertEqual(event.last_error, "legacy_stale_scan_recovered")
        self.assertTrue(
            AuditEvent.objects.filter(
                target_type="artifact",
                target_id=str(self.artifact.pk),
                event_type="artifact.scan.failed",
                metadata__reason="legacy_stale_scan_recovery",
            ).exists()
        )

    def test_broker_dead_letter_is_audited(self):
        self.event.attempts = 11
        self.event.save(update_fields=["attempts"])
        with patch(
            "apps.intake.tasks.scan_quarantine_artifact_task.apply_async",
            side_effect=RuntimeError("private broker detail"),
        ):
            result = dispatch_quarantine_scan_outbox_task()

        self.event.refresh_from_db()
        self.assertEqual(result["dead"], 1)
        self.assertEqual(self.event.status, ArtifactScanOutboxEvent.Status.DEAD)
        self.assertTrue(
            AuditEvent.objects.filter(
                target_type="artifact",
                target_id=str(self.artifact.pk),
                event_type="artifact.scan.dead_lettered",
                metadata__reason="broker_dispatch_failed",
            ).exists()
        )


    def test_stale_scan_recovery_requeues_outbox_event(self):
        self.artifact.state = Artifact.State.SCANNING
        self.artifact.save(update_fields=["state", "updated_at"])
        self.event.status = ArtifactScanOutboxEvent.Status.PUBLISHED
        self.event.published_at = timezone.now()
        self.event.worker_started_at = timezone.now() - timedelta(minutes=20)
        self.event.lease_token = uuid4()
        self.event.lease_expires_at = timezone.now() - timedelta(minutes=5)
        self.event.worker_attempts = 1
        self.event.save(
            update_fields=[
                "status",
                "published_at",
                "worker_started_at",
                "lease_token",
                "lease_expires_at",
                "worker_attempts",
            ]
        )

        recovered = recover_stale_scans(stale_minutes=15)

        self.artifact.refresh_from_db()
        self.event.refresh_from_db()
        self.assertEqual(recovered, 1)
        self.assertEqual(self.artifact.state, Artifact.State.FAILED)
        self.assertEqual(self.event.status, ArtifactScanOutboxEvent.Status.PENDING)
        self.assertEqual(self.event.last_error, "stale_scan_recovered")
        self.assertIsNone(self.event.lease_token)

    def test_stale_recovery_preserves_a_successful_scan_result(self):
        Artifact.objects.filter(pk=self.artifact.pk).update(
            state=Artifact.State.CLEAN,
            scanner_name="ClamAV",
            scanner_version="test",
            scan_details={"result": "clean"},
        )
        self.event.status = ArtifactScanOutboxEvent.Status.PUBLISHED
        self.event.lease_token = uuid4()
        self.event.lease_expires_at = timezone.now() - timedelta(seconds=1)
        self.event.save(
            update_fields=["status", "lease_token", "lease_expires_at"]
        )

        recovered = recover_stale_scans()

        self.artifact.refresh_from_db()
        self.event.refresh_from_db()
        self.assertEqual(recovered, 1)
        self.assertEqual(self.artifact.state, Artifact.State.CLEAN)
        self.assertEqual(self.event.status, ArtifactScanOutboxEvent.Status.COMPLETED)

class FakeScanner:
    scan_count = 0

    def scan_stream(self, source, max_bytes):
        self.scan_count += 1
        return {"result": "clean", "response": "stream: OK", "bytes_scanned": 10}

    def version(self):
        return "ClamAV test build"


class UnavailableScanner:
    def scan_stream(self, source, max_bytes):
        raise OSError("private scanner detail")

    def version(self):
        return "ClamAV test build"




@skipUnless(connection.vendor == "postgresql", "PostgreSQL row-lock behavior only")
class PostgreSQLDispatchConcurrencyTests(TransactionTestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="postgres-scan-owner", password="Strong-password-123"
        )
        organization = Organization.objects.create(name="PG scan lab", slug="pg-scan-lab")
        Membership.objects.create(organization=organization, user=self.user, role="owner")
        dataset = Dataset.objects.create(
            organization=organization, name="PG scan dataset", created_by=self.user
        )
        client = APIClient()
        client.force_authenticate(self.user)
        response = client.post(
            f"/api/v1/datasets/{dataset.pk}/uploads/",
            {"file": SimpleUploadedFile("sample.csv", b"name,value\nalpha,1\n")},
            format="multipart",
        )
        self.artifact = Artifact.objects.get(pk=response.data["artifact_id"])
        self.event = ArtifactScanOutboxEvent.objects.get(artifact=self.artifact)
        self.addCleanup(self.artifact.file.storage.delete, self.artifact.file.name)

    def test_concurrent_dispatchers_publish_a_reserved_event_once(self):
        publisher_entered = Event()
        release_publisher = Event()

        def delayed_publish(**kwargs):
            publisher_entered.set()
            release_publisher.wait(timeout=10)

        def dispatch_in_thread():
            close_old_connections()
            try:
                return dispatch_quarantine_scan_outbox_task()
            finally:
                close_old_connections()

        with patch(
            "apps.intake.tasks.scan_quarantine_artifact_task.apply_async",
            side_effect=delayed_publish,
        ) as publish:
            first = Thread(target=dispatch_in_thread)
            first.start()
            self.assertTrue(publisher_entered.wait(timeout=5))
            second_result = dispatch_quarantine_scan_outbox_task()
            release_publisher.set()
            first.join(timeout=10)

        self.assertFalse(first.is_alive())
        self.assertEqual(second_result["published"], 0)
        self.assertEqual(publish.call_count, 1)
