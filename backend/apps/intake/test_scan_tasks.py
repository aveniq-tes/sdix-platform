import time
from datetime import timedelta
from threading import Barrier, Event, Lock, Thread
from unittest import skipUnless
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import CommandError, call_command
from django.db import close_old_connections, connection, connections, transaction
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
    rearm_dead_event,
    recover_stale_scans,
)
from .scan_policy import WORKER_MAX_ATTEMPTS

User = get_user_model()


class QuarantineScanOutboxTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.user = User.objects.create_user(
            username="scan-outbox-owner",
            password="Strong-password-123",
        )
        executing_identity = patch(
            "apps.intake.management.commands.scan_quarantine.get_executing_operator_username",
            return_value=self.user.username,
        )
        executing_identity.start()
        self.addCleanup(executing_identity.stop)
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

    def test_operator_rearm_resets_broker_delivery_and_worker_counters(self):
        cycles = (
            (12, 0, 0, Artifact.State.QUARANTINED),
            (2, 3, 0, Artifact.State.QUARANTINED),
            (0, 0, 3, Artifact.State.FAILED),
        )
        for broker_attempts, delivery_attempts, worker_attempts, artifact_state in cycles:
            with self.subTest(
                broker_attempts=broker_attempts,
                delivery_attempts=delivery_attempts,
                worker_attempts=worker_attempts,
            ):
                Artifact.objects.filter(pk=self.artifact.pk).update(state=artifact_state)
                self.event.status = ArtifactScanOutboxEvent.Status.DEAD
                self.event.attempts = broker_attempts
                self.event.delivery_attempts = delivery_attempts
                self.event.worker_attempts = worker_attempts
                self.event.save(
                    update_fields=[
                        "status",
                        "attempts",
                        "delivery_attempts",
                        "worker_attempts",
                    ]
                )

                call_command(
                    "scan_quarantine",
                    rearm_dead_event=str(self.event.pk),
                    reason="Reviewed scanner dead letter",
                )

                self.event.refresh_from_db()
                self.assertEqual(self.event.status, ArtifactScanOutboxEvent.Status.PENDING)
                self.assertEqual(self.event.attempts, 0)
                self.assertEqual(self.event.delivery_attempts, 0)
                self.assertEqual(self.event.worker_attempts, 0)
                self.artifact.refresh_from_db()
                self.assertEqual(self.artifact.state, artifact_state)
                audit = AuditEvent.objects.filter(
                    event_type="artifact.scan.dead_letter_rearmed",
                    target_id=str(self.artifact.pk),
                ).latest("created_at")
                self.assertEqual(audit.actor, self.user)
                self.assertEqual(audit.metadata["operator"], self.user.username)
                self.assertEqual(audit.metadata["reason"], "Reviewed scanner dead letter")
                self.assertEqual(audit.metadata["previous_broker_attempts"], broker_attempts)
                self.assertEqual(
                    audit.metadata["previous_delivery_attempts"], delivery_attempts
                )
                self.assertEqual(
                    audit.metadata["previous_worker_attempts"], worker_attempts
                )

    def test_dead_event_rearm_requires_owner_and_reason(self):
        self.event.status = ArtifactScanOutboxEvent.Status.DEAD
        self.event.save(update_fields=["status"])
        member = User.objects.create_user(
            username="scan-outbox-member",
            password="Strong-password-123",
        )
        Membership.objects.create(
            organization=self.organization,
            user=member,
            role=Membership.Role.MEMBER,
        )

        with patch(
            "apps.intake.management.commands.scan_quarantine.get_executing_operator_username",
            return_value=member.username,
        ):
            with self.assertRaises(CommandError):
                call_command(
                    "scan_quarantine",
                    rearm_dead_event=str(self.event.pk),
                    reason="Unauthorized retry",
                )
        with patch(
            "apps.intake.management.commands.scan_quarantine.get_executing_operator_username",
            return_value=None,
        ), self.assertRaises(CommandError):
            call_command(
                "scan_quarantine",
                rearm_dead_event=str(self.event.pk),
                reason="Missing executing identity",
            )
        with self.assertRaises(CommandError):
            call_command(
                "scan_quarantine",
                rearm_dead_event=str(self.event.pk),
                reason="",
            )
        self.user.is_active = False
        self.user.save(update_fields=["is_active"])
        with self.assertRaises(CommandError):
            call_command(
                "scan_quarantine",
                rearm_dead_event=str(self.event.pk),
                reason="Owner account is inactive",
            )

        self.event.refresh_from_db()
        self.assertEqual(self.event.status, ArtifactScanOutboxEvent.Status.DEAD)
        self.assertFalse(
            AuditEvent.objects.filter(
                event_type="artifact.scan.dead_letter_rearmed",
                target_id=str(self.artifact.pk),
            ).exists()
        )
        self.assertTrue(
            AuditEvent.objects.filter(
                event_type="artifact.scan.dead_letter_rearm_denied",
                target_id=str(self.artifact.pk),
                actor__isnull=True,
            ).exists()
        )

    def test_rearm_preserves_previous_error_and_ticket_in_audit(self):
        self.event.status = ArtifactScanOutboxEvent.Status.DEAD
        self.event.last_error = "scanner_failed_previous_reason"
        self.event.save(update_fields=["status", "last_error"])

        call_command(
            "scan_quarantine",
            rearm_dead_event=str(self.event.pk),
            reason="Operator reviewed storage and scanner outage",
            ticket="INC-54-123",
        )

        audit = AuditEvent.objects.get(
            event_type="artifact.scan.dead_letter_rearmed",
            target_id=str(self.artifact.pk),
        )
        self.assertEqual(audit.actor, self.user)
        self.assertEqual(
            audit.metadata["previous_last_error"],
            "scanner_failed_previous_reason",
        )
        self.assertEqual(audit.metadata["ticket"], "INC-54-123")
        self.assertEqual(audit.metadata["service_identity"], self.user.username)

    def test_rearm_rejects_arbitrary_operator_and_unicode_formatting(self):
        self.event.status = ArtifactScanOutboxEvent.Status.DEAD
        self.event.save(update_fields=["status"])

        with self.assertRaises(CommandError):
            call_command(
                "scan_quarantine",
                rearm_dead_event=str(self.event.pk),
                reason="Valid reason",
                operator="arbitrary-username",
            )
        with self.assertRaises(CommandError):
            call_command(
                "scan_quarantine",
                rearm_dead_event=str(self.event.pk),
                reason="Hidden \u202e override",
            )

        self.assertEqual(
            self.event.__class__.objects.get(pk=self.event.pk).status,
            ArtifactScanOutboxEvent.Status.DEAD,
        )
        denied = AuditEvent.objects.get(
            event_type="artifact.scan.dead_letter_rearm_denied",
            target_id=str(self.artifact.pk),
        )
        self.assertIsNone(denied.actor)
        self.assertEqual(denied.metadata["reason"], "operator_assertion_mismatch")

    def test_rearm_state_and_audit_roll_back_together(self):
        self.event.status = ArtifactScanOutboxEvent.Status.DEAD
        self.event.attempts = 7
        self.event.last_error = "broker_dispatch_failed"
        self.event.save(update_fields=["status", "attempts", "last_error"])

        with patch(
            "apps.intake.management.commands.scan_quarantine.record_event",
            side_effect=RuntimeError("audit insert failed"),
        ):
            with self.assertRaisesRegex(RuntimeError, "audit insert failed"):
                call_command(
                    "scan_quarantine",
                    rearm_dead_event=str(self.event.pk),
                    reason="Reviewed scanner dead letter",
                )

        self.event.refresh_from_db()
        self.assertEqual(self.event.status, ArtifactScanOutboxEvent.Status.DEAD)
        self.assertEqual(self.event.attempts, 7)
        self.assertEqual(self.event.last_error, "broker_dispatch_failed")
        self.assertFalse(
            AuditEvent.objects.filter(
                event_type="artifact.scan.dead_letter_rearmed",
                target_id=str(self.artifact.pk),
            ).exists()
        )

    def test_rearming_twice_is_rejected_without_overwriting_audit_history(self):
        self.event.status = ArtifactScanOutboxEvent.Status.DEAD
        self.event.attempts = 12
        self.event.save(update_fields=["status", "attempts"])

        call_command(
            "scan_quarantine",
            rearm_dead_event=str(self.event.pk),
            reason="Reviewed scanner dead letter",
        )
        with self.assertRaises(CommandError):
            call_command(
                "scan_quarantine",
                rearm_dead_event=str(self.event.pk),
                reason="Duplicate retry",
            )

        self.event.refresh_from_db()
        self.assertEqual(self.event.status, ArtifactScanOutboxEvent.Status.PENDING)
        self.assertEqual(self.event.attempts, 0)
        self.assertEqual(
            AuditEvent.objects.filter(
                event_type="artifact.scan.dead_letter_rearmed",
                target_id=str(self.artifact.pk),
            ).count(),
            1,
        )

    def test_rearmed_broker_cycle_is_still_bounded(self):
        self.event.status = ArtifactScanOutboxEvent.Status.DEAD
        self.event.attempts = 12
        self.event.save(update_fields=["status", "attempts"])
        call_command(
            "scan_quarantine",
            rearm_dead_event=str(self.event.pk),
            reason="Reviewed scanner dead letter",
        )

        for _ in range(12):
            ArtifactScanOutboxEvent.objects.filter(pk=self.event.pk).update(
                next_attempt_at=timezone.now()
            )
            with patch(
                "apps.intake.tasks.scan_quarantine_artifact_task.apply_async",
                side_effect=RuntimeError("private broker detail"),
            ):
                dispatch_quarantine_scan_outbox_task()
            self.event.refresh_from_db()
            if self.event.status == ArtifactScanOutboxEvent.Status.DEAD:
                break

        self.assertEqual(self.event.attempts, 12)
        self.assertEqual(self.event.status, ArtifactScanOutboxEvent.Status.DEAD)
        audit = AuditEvent.objects.get(
            event_type="artifact.scan.dead_letter_rearmed",
            target_id=str(self.artifact.pk),
        )
        self.assertEqual(audit.metadata["previous_broker_attempts"], 12)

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
        cache.clear()
        self.addCleanup(cache.clear)
        self.user = User.objects.create_user(
            username="postgres-scan-owner", password="Strong-password-123"
        )
        executing_identity = patch(
            "apps.intake.management.commands.scan_quarantine.get_executing_operator_username",
            return_value=self.user.username,
        )
        executing_identity.start()
        self.addCleanup(executing_identity.stop)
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
                connections.close_all()

        with patch(
            "apps.intake.tasks.scan_quarantine_artifact_task.apply_async",
            side_effect=delayed_publish,
        ) as publish:
            first = Thread(target=dispatch_in_thread)
            try:
                first.start()
                self.assertTrue(publisher_entered.wait(timeout=5))
                second_result = dispatch_quarantine_scan_outbox_task()
            finally:
                release_publisher.set()
                if first.ident is not None:
                    first.join(timeout=10)

        self.assertFalse(first.is_alive())
        self.assertEqual(second_result["published"], 0)
        self.assertEqual(publish.call_count, 1)

    def test_dispatcher_does_not_lock_the_artifact_row(self):
        artifact_locked = Event()
        release_artifact = Event()
        dispatch_finished = Event()
        errors = []

        def hold_artifact_lock():
            close_old_connections()
            try:
                with transaction.atomic():
                    Artifact.objects.select_for_update().get(pk=self.artifact.pk)
                    artifact_locked.set()
                    if not release_artifact.wait(timeout=10):
                        raise AssertionError("Artifact lock holder was not released.")
            except Exception as exc:
                errors.append(exc)
            finally:
                connections.close_all()

        def dispatch():
            close_old_connections()
            try:
                with patch(
                    "apps.intake.tasks.scan_quarantine_artifact_task.apply_async"
                ):
                    dispatch_quarantine_scan_outbox_task()
            except Exception as exc:
                errors.append(exc)
            finally:
                dispatch_finished.set()
                connections.close_all()

        lock_holder = Thread(target=hold_artifact_lock)
        dispatcher = Thread(target=dispatch)
        try:
            lock_holder.start()
            self.assertTrue(artifact_locked.wait(timeout=5))
            dispatcher.start()
            self.assertTrue(
                dispatch_finished.wait(timeout=3),
                "Dispatcher waited on the artifact row while reserving its outbox event.",
            )
        finally:
            release_artifact.set()
            if lock_holder.ident is not None:
                lock_holder.join(timeout=10)
            if dispatcher.ident is not None:
                dispatcher.join(timeout=10)

        self.assertFalse(lock_holder.is_alive())
        self.assertFalse(dispatcher.is_alive())
        self.assertEqual(errors, [])
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, ArtifactScanOutboxEvent.Status.PUBLISHED)

    def test_worker_rechecks_lease_after_waiting_for_outbox_lock(self):
        token = uuid4()
        lease_expires_at = timezone.now() + timedelta(seconds=2)
        self.event.status = ArtifactScanOutboxEvent.Status.PUBLISHED
        self.event.lease_token = token
        self.event.lease_expires_at = lease_expires_at
        self.event.save(
            update_fields=["status", "lease_token", "lease_expires_at"]
        )

        select_started = Event()
        worker_result = []
        worker_errors = []
        scans = []

        class CountingScanner:
            def scan_stream(self, source, max_bytes):
                scans.append(True)
                return {"result": "clean", "response": "stream: OK", "bytes_scanned": 10}

            def version(self):
                return "ClamAV test build"

        def observe_select_for_update(execute, sql, params, many, context):
            sql_upper = sql.upper()
            if (
                "FOR UPDATE" in sql_upper
                and ArtifactScanOutboxEvent._meta.db_table.upper() in sql_upper
            ):
                select_started.set()
            return execute(sql, params, many, context)

        def run_worker():
            close_old_connections()
            try:
                with connection.execute_wrapper(observe_select_for_update):
                    worker_result.append(
                        process_artifact(
                            str(self.artifact.pk),
                            scanner=CountingScanner(),
                            event_id=str(self.event.pk),
                            lease_token=str(token),
                        )
                    )
            except Exception as exc:
                worker_errors.append(exc)
            finally:
                connections.close_all()

        worker = Thread(target=run_worker)
        try:
            with transaction.atomic():
                ArtifactScanOutboxEvent.objects.select_for_update().get(pk=self.event.pk)
                worker.start()
                self.assertTrue(select_started.wait(timeout=5))
                time.sleep(max(0, (lease_expires_at - timezone.now()).total_seconds()) + 0.1)
        finally:
            if worker.ident is not None:
                worker.join(timeout=10)
        self.assertFalse(worker.is_alive())
        self.assertEqual(worker_errors, [])
        self.assertEqual(worker_result, [Artifact.State.QUARANTINED])
        self.assertEqual(scans, [])
        self.artifact.refresh_from_db()
        self.event.refresh_from_db()
        self.assertEqual(self.artifact.state, Artifact.State.QUARANTINED)
        self.assertEqual(self.event.status, ArtifactScanOutboxEvent.Status.PUBLISHED)

    def test_concurrent_dead_event_rearms_are_serialized(self):
        self.event.status = ArtifactScanOutboxEvent.Status.DEAD
        self.event.attempts = 12
        self.event.delivery_attempts = 3
        self.event.worker_attempts = 3
        self.event.save(
            update_fields=["status", "attempts", "delivery_attempts", "worker_attempts"]
        )
        start = Barrier(3)
        result_lock = Lock()
        outcomes = []
        worker_errors = []

        def rearm_in_thread():
            outcome = None
            try:
                close_old_connections()
                start.wait(timeout=10)
                rearm_dead_event(
                    self.event.pk,
                    "Concurrent operator review",
                )
            except CommandError:
                outcome = "rejected"
            except Exception as exc:
                with result_lock:
                    worker_errors.append(exc)
            else:
                outcome = "rearmed"
            finally:
                try:
                    connections.close_all()
                except Exception as exc:
                    with result_lock:
                        worker_errors.append(exc)
                if outcome is not None:
                    with result_lock:
                        outcomes.append(outcome)

        threads = [Thread(target=rearm_in_thread) for _ in range(2)]
        barrier_released = False
        try:
            for thread in threads:
                thread.start()
            start.wait(timeout=10)
            barrier_released = True
        finally:
            if not barrier_released:
                start.abort()
            for thread in threads:
                if thread.ident is not None:
                    thread.join(timeout=10)

        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertEqual(worker_errors, [])
        self.assertCountEqual(outcomes, ["rearmed", "rejected"])
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, ArtifactScanOutboxEvent.Status.PENDING)
        self.assertEqual(self.event.attempts, 0)
        self.assertEqual(
            AuditEvent.objects.filter(
                event_type="artifact.scan.dead_letter_rearmed",
                target_id=str(self.artifact.pk),
            ).count(),
            1,
        )

    def test_rearm_racing_with_active_scan_and_stale_recovery_is_fenced(self):
        token = uuid4()
        self.event.status = ArtifactScanOutboxEvent.Status.PUBLISHED
        self.event.lease_token = token
        self.event.lease_expires_at = timezone.now() + timedelta(minutes=5)
        self.event.worker_started_at = None
        self.event.worker_attempts = WORKER_MAX_ATTEMPTS - 1
        self.event.save(
            update_fields=[
                "status",
                "lease_token",
                "lease_expires_at",
                "worker_started_at",
                "worker_attempts",
            ]
        )

        scan_entered = Event()
        release_scan = Event()
        worker_result = []
        worker_errors = []

        class BlockingScanner:
            def scan_stream(self, source, max_bytes):
                scan_entered.set()
                if not release_scan.wait(timeout=10):
                    raise AssertionError("Blocked scan was not released.")
                return {"result": "clean", "response": "stream: OK", "bytes_scanned": 10}

            def version(self):
                return "ClamAV test build"

        def run_scan():
            close_old_connections()
            try:
                worker_result.append(
                    process_artifact(
                        str(self.artifact.pk),
                        scanner=BlockingScanner(),
                        event_id=str(self.event.pk),
                        lease_token=str(token),
                    )
                )
            except Exception as exc:
                worker_errors.append(exc)
            finally:
                connections.close_all()

        worker = Thread(target=run_scan)
        worker.start()
        start = Barrier(3)
        outcomes = {}
        errors = []

        def run_recovery():
            close_old_connections()
            try:
                start.wait(timeout=10)
                outcomes["recovery"] = recover_stale_scans()
            except Exception as exc:
                errors.append(exc)
            finally:
                connections.close_all()

        def run_rearm():
            close_old_connections()
            try:
                start.wait(timeout=10)
                rearm_dead_event(
                    self.event.pk,
                    "Reviewed stale scan dead letter",
                )
                outcomes["rearm"] = "rearmed"
            except CommandError:
                outcomes["rearm"] = "rejected"
            except Exception as exc:
                errors.append(exc)
            finally:
                connections.close_all()

        recovery = Thread(target=run_recovery)
        rearm = Thread(target=run_rearm)
        barrier_released = False
        try:
            self.assertTrue(scan_entered.wait(timeout=5))

            # Simulate the worker lease expiring while the scanner is still running.
            ArtifactScanOutboxEvent.objects.filter(pk=self.event.pk).update(
                lease_expires_at=timezone.now() - timedelta(seconds=1)
            )
            recovery.start()
            rearm.start()
            start.wait(timeout=10)
            barrier_released = True
            recovery.join(timeout=10)
            rearm.join(timeout=10)
            self.assertFalse(recovery.is_alive())
            self.assertFalse(rearm.is_alive())
            self.assertEqual(errors, [])
            self.assertEqual(outcomes.get("recovery"), 1)
            self.assertIn(outcomes.get("rearm"), {"rearmed", "rejected"})
        finally:
            if not barrier_released:
                start.abort()
            release_scan.set()
            for thread in (recovery, rearm, worker):
                if thread.ident is not None:
                    thread.join(timeout=10)

        self.assertFalse(worker.is_alive())
        self.assertEqual(worker_errors, [])
        self.assertEqual(worker_result, [Artifact.State.FAILED])
        self.artifact.refresh_from_db()
        self.event.refresh_from_db()
        self.assertEqual(self.artifact.state, Artifact.State.FAILED)
        if outcomes["rearm"] == "rearmed":
            self.assertEqual(self.event.status, ArtifactScanOutboxEvent.Status.PENDING)
            self.assertEqual(self.event.worker_attempts, 0)
            self.assertEqual(
                AuditEvent.objects.filter(
                    event_type="artifact.scan.dead_letter_rearmed",
                    target_id=str(self.artifact.pk),
                ).count(),
                1,
            )
        else:
            self.assertEqual(self.event.status, ArtifactScanOutboxEvent.Status.DEAD)
            self.assertEqual(self.event.worker_attempts, WORKER_MAX_ATTEMPTS)
            self.assertEqual(
                AuditEvent.objects.filter(
                    event_type="artifact.scan.dead_letter_rearmed",
                    target_id=str(self.artifact.pk),
                ).count(),
                0,
            )

    def test_owner_rearm_does_not_lock_auth_user_row(self):
        self.event.status = ArtifactScanOutboxEvent.Status.DEAD
        self.event.save(update_fields=["status"])
        user_locked = Event()
        release_user = Event()
        rearm_finished = Event()
        errors = []

        def hold_user_lock():
            close_old_connections()
            try:
                with transaction.atomic():
                    User.objects.select_for_update().get(pk=self.user.pk)
                    user_locked.set()
                    if not release_user.wait(timeout=10):
                        raise AssertionError("User lock holder was not released.")
            except Exception as exc:
                errors.append(exc)
            finally:
                connections.close_all()

        def rearm():
            close_old_connections()
            try:
                with patch(
                    "apps.intake.management.commands.scan_quarantine.record_event"
                ):
                    rearm_dead_event(
                        self.event.pk,
                        "Reviewed owner authorization",
                    )
            except Exception as exc:
                errors.append(exc)
            finally:
                rearm_finished.set()
                connections.close_all()

        lock_holder = Thread(target=hold_user_lock)
        rearm_thread = Thread(target=rearm)
        try:
            lock_holder.start()
            self.assertTrue(user_locked.wait(timeout=5))
            rearm_thread.start()
            self.assertTrue(
                rearm_finished.wait(timeout=3),
                "Re-arm unexpectedly waited on the auth_user row.",
            )
        finally:
            release_user.set()
            if lock_holder.ident is not None:
                lock_holder.join(timeout=10)
            if rearm_thread.ident is not None:
                rearm_thread.join(timeout=10)

        self.assertFalse(lock_holder.is_alive())
        self.assertFalse(rearm_thread.is_alive())
        self.assertEqual(errors, [])
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, ArtifactScanOutboxEvent.Status.PENDING)
