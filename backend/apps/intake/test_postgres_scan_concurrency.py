"""PostgreSQL-only race tests for quarantine scan retry and outbox dispatch.

Independent connections and real transactions are required: SQLite cannot
verify the row-locking behavior used by the retry and dispatcher services.
"""
import threading
from datetime import timedelta
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection, connections
from django.test import TransactionTestCase, skipUnlessDBFeature
from django.utils import timezone
from rest_framework.test import APIClient

from apps.audit.models import AuditEvent
from apps.datasets.models import Dataset
from apps.intake.models import Artifact, ArtifactScanOutboxEvent
from apps.intake.tasks import dispatch_quarantine_scan_outbox_task
from apps.intake.management.commands.scan_quarantine import recover_stale_scans
from apps.organizations.models import Membership, Organization


User = get_user_model()


@skipUnlessDBFeature("has_select_for_update")
class PostgresArtifactScanConcurrencyTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        if connection.vendor != "postgresql":
            self.skipTest("Scan concurrency guarantees require PostgreSQL row locks.")

        self.user = User.objects.create_user(
            username="pg-scan-concurrency-owner",
            password="Strong-test-password-123",
        )
        self.organization = Organization.objects.create(
            name="Postgres Scan Concurrency Lab",
            slug="pg-scan-concurrency-lab",
        )
        Membership.objects.create(
            organization=self.organization,
            user=self.user,
            role=Membership.Role.OWNER,
        )
        self.dataset = Dataset.objects.create(
            organization=self.organization,
            name="Concurrent scan dataset",
            created_by=self.user,
        )

        client = APIClient()
        client.force_authenticate(self.user)
        response = client.post(
            f"/api/v1/datasets/{self.dataset.pk}/uploads/",
            {"file": SimpleUploadedFile("race.csv", b"name,value\\nalpha,1\\n")},
            format="multipart",
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.artifact = Artifact.objects.get(pk=response.data["artifact_id"])
        self.event = ArtifactScanOutboxEvent.objects.get(artifact=self.artifact)
        self.addCleanup(self.artifact.file.storage.delete, self.artifact.file.name)
        self.retry_url = (
            f"/api/v1/organizations/{self.organization.pk}/artifacts/"
            f"{self.artifact.pk}/scan-retry/"
        )

    def run_concurrently(self, functions):
        barrier = threading.Barrier(len(functions))

        def run(function):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                return function()
            finally:
                # Thread-local connections survive close_old_connections() in
                # this test runner; close them explicitly so PostgreSQL can drop
                # the temporary test database after the race tests finish.
                connections.close_all()

        with ThreadPoolExecutor(max_workers=len(functions)) as pool:
            futures = [pool.submit(run, function) for function in functions]
            return [future.result(timeout=30) for future in futures]

    def mark_failed_with_published_event(self):
        self.artifact.state = Artifact.State.FAILED
        self.artifact.scan_details = {"error_type": "ScannerUnavailable"}
        self.artifact.save(update_fields=["state", "scan_details", "updated_at"])
        self.event.status = ArtifactScanOutboxEvent.Status.PUBLISHED
        self.event.published_at = self.artifact.updated_at
        self.event.save(update_fields=["status", "published_at"])

    def retry_request(self):
        user = User.objects.get(pk=self.user.pk)
        client = APIClient()
        client.force_authenticate(user)
        return client.post(self.retry_url, {}, format="json")

    def test_two_simultaneous_retries_create_one_pending_request_and_audit(self):
        self.mark_failed_with_published_event()

        responses = self.run_concurrently([self.retry_request, self.retry_request])

        self.assertEqual([response.status_code for response in responses], [200, 200])
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, ArtifactScanOutboxEvent.Status.PENDING)
        self.assertEqual(self.event.attempts, 0)
        self.assertEqual(
            ArtifactScanOutboxEvent.objects.filter(artifact=self.artifact).count(),
            1,
        )
        self.assertEqual(
            AuditEvent.objects.filter(
                organization=self.organization,
                event_type="artifact.scan.retry_requested",
                target_id=str(self.artifact.pk),
            ).count(),
            1,
        )
        self.assertEqual(
            sum(not response.data["already_queued"] for response in responses),
            1,
        )

    def test_concurrent_retry_and_dispatch_cannot_lose_scan_request(self):
        self.mark_failed_with_published_event()
        publish_lock = threading.Lock()
        published_artifact_ids = []

        def publish(**kwargs):
            with publish_lock:
                published_artifact_ids.append(kwargs["args"][0])

        with patch(
            "apps.intake.tasks.scan_quarantine_artifact_task.apply_async",
            side_effect=publish,
        ):
            self.run_concurrently(
                [
                    self.retry_request,
                    dispatch_quarantine_scan_outbox_task,
                ]
            )
            # If the dispatcher observed the old PUBLISHED state first, the
            # retry remains pending. A subsequent dispatch must still publish it.
            dispatch_quarantine_scan_outbox_task()

        self.event.refresh_from_db()
        self.assertEqual(self.event.status, ArtifactScanOutboxEvent.Status.PUBLISHED)
        self.assertIsNotNone(self.event.published_at)
        self.assertEqual(published_artifact_ids, [str(self.artifact.pk)])
        self.assertEqual(
            AuditEvent.objects.filter(
                organization=self.organization,
                event_type="artifact.scan.retry_requested",
                target_id=str(self.artifact.pk),
            ).count(),
            1,
        )
        self.assertEqual(
            AuditEvent.objects.filter(
                organization=self.organization,
                event_type="artifact.scan.dispatched",
                target_id=str(self.artifact.pk),
            ).count(),
            1,
        )

    def test_two_dispatchers_do_not_publish_same_pending_event_twice(self):
        publish_lock = threading.Lock()
        published_artifact_ids = []

        def publish(**kwargs):
            with publish_lock:
                published_artifact_ids.append(kwargs["args"][0])

        with patch(
            "apps.intake.tasks.scan_quarantine_artifact_task.apply_async",
            side_effect=publish,
        ):
            results = self.run_concurrently(
                [
                    dispatch_quarantine_scan_outbox_task,
                    dispatch_quarantine_scan_outbox_task,
                ]
            )

        self.event.refresh_from_db()
        self.assertEqual(self.event.status, ArtifactScanOutboxEvent.Status.PUBLISHED)
        self.assertEqual(published_artifact_ids, [str(self.artifact.pk)])
        self.assertEqual(sum(result["scheduled"] for result in results), 1)
        self.assertEqual(
            AuditEvent.objects.filter(
                organization=self.organization,
                event_type="artifact.scan.dispatched",
                target_id=str(self.artifact.pk),
            ).count(),
            1,
        )

    def test_expired_dispatch_reservation_is_recovered(self):
        self.event.status = ArtifactScanOutboxEvent.Status.DISPATCHING
        self.event.dispatching_at = timezone.now() - timedelta(minutes=2)
        self.event.save(update_fields=["status", "dispatching_at"])

        recovered = recover_stale_scans(stale_minutes=1)

        self.event.refresh_from_db()
        self.assertEqual(recovered, 1)
        self.assertEqual(self.event.status, ArtifactScanOutboxEvent.Status.PENDING)
        self.assertIsNone(self.event.dispatching_at)
        self.assertEqual(
            AuditEvent.objects.filter(
                organization=self.organization,
                event_type="artifact.scan.dispatch_recovery_scheduled",
                target_id=str(self.artifact.pk),
            ).count(),
            1,
        )
