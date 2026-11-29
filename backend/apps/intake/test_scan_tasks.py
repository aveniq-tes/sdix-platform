from datetime import timedelta
import uuid
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.audit.models import AuditEvent
from apps.datasets.models import Dataset
from apps.organizations.models import Membership, Organization
from .models import Artifact, ArtifactScanOutboxEvent
from .tasks import (
    _record_dispatch_failure,
    dispatch_quarantine_scan_outbox_task,
    scan_quarantine_artifact_task,
)
from .management.commands.scan_quarantine import recover_stale_scans, process_artifact

User = get_user_model()


class QuarantineScanOutboxTests(TransactionTestCase):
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

    def test_upload_creates_pending_scan_event(self):
        self.assertEqual(self.artifact.state, Artifact.State.QUARANTINED)
        self.assertEqual(self.event.status, ArtifactScanOutboxEvent.Status.PENDING)
        self.assertEqual(self.event.attempts, 0)

    def test_dispatch_publishes_to_dedicated_scanning_queue(self):
        def assert_committed_before_publish(**kwargs):
            # The original upload transaction has committed before the callback.
            # The dispatcher then holds the outbox row lock during broker publish.
            self.assertTrue(connection.in_atomic_block)
            self.assertTrue(Artifact.objects.filter(pk=self.artifact.pk).exists())
            self.assertEqual(
                ArtifactScanOutboxEvent.objects.get(pk=self.event.pk).status,
                ArtifactScanOutboxEvent.Status.DISPATCHING,
            )

        with patch(
            "apps.intake.tasks.scan_quarantine_artifact_task.apply_async",
            side_effect=assert_committed_before_publish,
        ) as publish:
            result = dispatch_quarantine_scan_outbox_task()
        self.event.refresh_from_db()
        self.assertEqual(result, {"scheduled": 1})
        self.assertEqual(self.event.status, ArtifactScanOutboxEvent.Status.PUBLISHED)
        self.assertIsNotNone(self.event.published_at)
        publish.assert_called_once_with(
            args=[str(self.artifact.pk)],
            queue="scanning",
            task_id=f"artifact-scan-outbox-{self.event.pk}",
        )
        self.assertTrue(
            AuditEvent.objects.filter(
                organization=self.organization,
                event_type="artifact.scan.dispatched",
                target_id=str(self.artifact.pk),
            ).exists()
        )

    def test_broker_failure_is_retried_without_leaking_exception_text(self):
        with patch(
            "apps.intake.tasks.scan_quarantine_artifact_task.apply_async",
            side_effect=RuntimeError("sensitive broker detail"),
        ):
            result = dispatch_quarantine_scan_outbox_task()
        self.event.refresh_from_db()
        self.assertEqual(result, {"scheduled": 1})
        self.assertEqual(self.event.attempts, 1)
        self.assertEqual(self.event.last_error, "broker_dispatch_failed")
        self.assertGreater(self.event.next_attempt_at, timezone.now())
        self.assertTrue(
            AuditEvent.objects.filter(
                organization=self.organization,
                event_type="artifact.scan.dispatch_retry_scheduled",
                target_id=str(self.artifact.pk),
            ).exists()
        )

    def test_dispatch_dead_letters_after_bounded_failures_and_audits_it(self):
        for _ in range(12):
            _record_dispatch_failure(
                self.event.pk, RuntimeError("private broker diagnostic")
            )
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, ArtifactScanOutboxEvent.Status.DEAD)
        self.assertEqual(self.event.attempts, 12)
        self.assertTrue(
            AuditEvent.objects.filter(
                organization=self.organization,
                event_type="artifact.scan.dispatch_dead_lettered",
                target_id=str(self.artifact.pk),
            ).exists()
        )

    def test_scanner_start_and_completion_are_audited(self):
        class CleanScanner:
            def scan_stream(inner_self, source, max_bytes):
                return {
                    "result": "clean",
                    "response": "stream: OK",
                    "bytes_scanned": self.artifact.byte_size,
                }

            def version(inner_self):
                return "ClamAV test build"

        result = process_artifact(self.artifact.pk, CleanScanner())
        self.assertEqual(result, Artifact.State.CLEAN)
        event_types = set(
            AuditEvent.objects.filter(
                organization=self.organization,
                target_id=str(self.artifact.pk),
            ).values_list("event_type", flat=True)
        )
        self.assertIn("artifact.scan.started", event_types)
        self.assertIn("artifact.scan.completed", event_types)

    def test_scan_task_delegates_to_existing_fail_closed_scanner(self):
        with patch("apps.intake.tasks.process_artifact", return_value=Artifact.State.CLEAN) as process:
            result = scan_quarantine_artifact_task.run(str(self.artifact.pk))
        self.assertEqual(result, Artifact.State.CLEAN)
        process.assert_called_once_with(str(self.artifact.pk))

    def test_late_worker_cannot_overwrite_a_reclaimed_scan_attempt(self):
        replacement_token = uuid.uuid4()

        class SlowScanner:
            def scan_stream(inner_self, source, max_bytes):
                Artifact.objects.filter(pk=self.artifact.pk).update(
                    scan_token=replacement_token
                )
                return {
                    "result": "clean",
                    "response": "stream: OK",
                    "bytes_scanned": self.artifact.byte_size,
                }

            def version(inner_self):
                return "ClamAV test build"

        result = process_artifact(self.artifact.pk, SlowScanner())
        self.artifact.refresh_from_db()
        self.assertIsNone(result)
        self.assertEqual(self.artifact.state, Artifact.State.SCANNING)
        self.assertEqual(self.artifact.scan_token, replacement_token)

    def test_stale_scan_recovery_requeues_outbox_event(self):
        self.artifact.state = Artifact.State.SCANNING
        self.artifact.scan_token = uuid.uuid4()
        self.artifact.save(update_fields=["state", "scan_token", "updated_at"])
        Artifact.objects.filter(pk=self.artifact.pk).update(
            updated_at=timezone.now() - timedelta(minutes=20)
        )
        self.event.status = ArtifactScanOutboxEvent.Status.PUBLISHED
        self.event.published_at = timezone.now()
        self.event.save(update_fields=["status", "published_at"])

        recovered = recover_stale_scans(stale_minutes=15)
        self.artifact.refresh_from_db()
        self.event.refresh_from_db()
        self.assertEqual(recovered, 1)
        self.assertEqual(self.artifact.state, Artifact.State.FAILED)
        self.assertIsNone(self.artifact.scan_token)
        self.assertEqual(self.event.status, ArtifactScanOutboxEvent.Status.PENDING)
        self.assertIsNone(self.event.published_at)
        self.assertEqual(self.event.last_error, "stale_scan_recovered")
        self.assertTrue(
            AuditEvent.objects.filter(
                organization=self.organization,
                event_type="artifact.scan.recovery_scheduled",
                target_id=str(self.artifact.pk),
            ).exists()
        )
