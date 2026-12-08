import errno
import hashlib
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from apps.audit.models import AuditEvent
from apps.datasets.models import Dataset
from apps.organizations.models import Membership, Organization
from .management.commands.scan_quarantine import process_artifact
from .models import Artifact, ArtifactScanOutboxEvent


User = get_user_model()


class ArtifactScanIntegrityTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.user = User.objects.create_user(
            username="integrity-owner",
            password="Strong-password-123",
        )
        self.organization = Organization.objects.create(
            name="Integrity Lab",
            slug="integrity-lab",
        )
        Membership.objects.create(
            organization=self.organization,
            user=self.user,
            role=Membership.Role.OWNER,
        )
        self.dataset = Dataset.objects.create(
            organization=self.organization,
            name="Integrity dataset",
            created_by=self.user,
        )
        self.raw = b"name,value\nalpha,1\n"
        client = APIClient()
        client.force_authenticate(self.user)
        response = client.post(
            f"/api/v1/datasets/{self.dataset.pk}/uploads/",
            {"file": SimpleUploadedFile("integrity.csv", self.raw)},
            format="multipart",
        )
        self.assertEqual(response.status_code, 201)
        self.artifact = Artifact.objects.get(pk=response.data["artifact_id"])
        self.addCleanup(self.artifact.file.storage.delete, self.artifact.file.name)

    def replace_stored_object(self, content):
        with self.artifact.file.storage.open(self.artifact.file.name, "wb") as target:
            target.write(content)

    def scan_with(self, scanner, retry_failed=False):
        return process_artifact(
            self.artifact.pk,
            scanner=scanner,
            retry_failed=retry_failed,
        )

    def test_unmodified_object_is_verified_and_scanned(self):
        scanner = RecordingScanner()

        state = self.scan_with(scanner)

        self.assertEqual(state, Artifact.State.CLEAN)
        self.assertEqual(scanner.contents, [self.raw])
        self.artifact.refresh_from_db()
        self.assertEqual(self.artifact.state, Artifact.State.CLEAN)
        self.assertEqual(
            self.artifact.scan_details["sha256"],
            hashlib.sha256(self.raw).hexdigest(),
        )

    def test_changed_object_fails_integrity_before_scanner(self):
        self.replace_stored_object(b"name,value\nbravo,2\n")
        scanner = RecordingScanner()

        state = self.scan_with(scanner)

        self.assert_integrity_failure(state, scanner, "checksum_mismatch")

    def test_truncated_object_fails_integrity_before_scanner(self):
        self.replace_stored_object(self.raw[:-1])
        scanner = RecordingScanner()

        state = self.scan_with(scanner)

        self.assert_integrity_failure(state, scanner, "size_mismatch")

    def test_recorded_byte_size_mismatch_fails_before_scanner(self):
        Artifact.objects.filter(pk=self.artifact.pk).update(byte_size=len(self.raw) + 1)
        scanner = RecordingScanner()

        state = self.scan_with(scanner)

        self.assert_integrity_failure(state, scanner, "size_mismatch")

    def test_recorded_sha256_mismatch_fails_before_scanner(self):
        Artifact.objects.filter(pk=self.artifact.pk).update(
            checksum_sha256=hashlib.sha256(b"different content").hexdigest()
        )
        scanner = RecordingScanner()

        state = self.scan_with(scanner)

        self.assert_integrity_failure(state, scanner, "checksum_mismatch")

    def test_scanner_receives_the_verified_snapshot_without_reopening_storage(self):
        storage = self.artifact.file.storage
        original_open = storage.open
        calls = []

        def changed_on_reopen(name, mode="rb"):
            calls.append((name, mode))
            if len(calls) == 1:
                return original_open(name, mode)
            raise AssertionError("mutable storage object was reopened after verification")

        scanner = RecordingScanner()
        with patch.object(storage, "open", side_effect=changed_on_reopen):
            state = self.scan_with(scanner)

        self.assertEqual(state, Artifact.State.CLEAN)
        self.assertEqual(calls, [(self.artifact.file.name, "rb")])
        self.assertEqual(scanner.contents, [self.raw])

    def test_interrupted_storage_read_is_retryable_and_fails_closed(self):
        class InterruptedStream:
            def __init__(inner_self):
                inner_self.reads = 0

            def __enter__(inner_self):
                return inner_self

            def __exit__(inner_self, *args):
                return None

            def read(inner_self, size=-1):
                inner_self.reads += 1
                if inner_self.reads == 1:
                    return self.raw[:4]
                raise OSError("private storage path and object details")

            def close(inner_self):
                return None

        scanner = RecordingScanner()
        with patch.object(
            self.artifact.file.storage,
            "open",
            return_value=InterruptedStream(),
        ):
            state = self.scan_with(scanner)

        self.assertRetryableInfrastructureFailure(state, scanner, "storage_read_failed")

    def test_artifact_metadata_mutation_during_scan_rejects_verdict(self):
        self.assert_metadata_mutation_rejected(
            {"checksum_sha256": hashlib.sha256(b"replacement").hexdigest()},
            "metadata_checksum_changed",
        )

    def test_artifact_size_mutation_during_scan_rejects_verdict(self):
        self.assert_metadata_mutation_rejected(
            {"byte_size": len(self.raw) + 1},
            "metadata_size_changed",
        )

    def test_artifact_storage_key_mutation_during_scan_rejects_verdict(self):
        self.assert_metadata_mutation_rejected(
            {"file": f"{self.artifact.file.name}.replacement"},
            "storage_key_changed",
        )

    def assert_metadata_mutation_rejected(self, updates, reason):
        class MutatingScanner(RecordingScanner):
            def scan_stream(inner_self, source, max_bytes):
                contents = source.read()
                inner_self.contents.append(contents)
                Artifact.objects.filter(pk=self.artifact.pk).update(**updates)
                return {
                    "result": "clean",
                    "response": "stream: OK",
                    "bytes_scanned": len(contents),
                }

        scanner = MutatingScanner()
        state = self.scan_with(scanner)

        self.assertEqual(state, Artifact.State.FAILED)
        self.assertEqual(scanner.contents, [self.raw])
        self.artifact.refresh_from_db()
        self.assertEqual(self.artifact.state, Artifact.State.FAILED)
        self.assertEqual(
            self.artifact.scan_details,
            {
                "error_type": "artifact_integrity_failure",
                "reason": reason,
            },
        )
        outbox_event = ArtifactScanOutboxEvent.objects.get(artifact=self.artifact)
        self.assertEqual(outbox_event.status, ArtifactScanOutboxEvent.Status.DEAD)
        event = AuditEvent.objects.get(
            event_type="artifact.scan.integrity_failed",
            target_id=str(self.artifact.pk),
        )
        self.assertEqual(event.metadata["reason"], reason)

    def test_snapshot_creation_enospc_is_retryable_infrastructure_failure(self):
        scanner = RecordingScanner()
        with patch(
            "apps.intake.management.commands.scan_quarantine.tempfile.SpooledTemporaryFile",
            side_effect=OSError(errno.ENOSPC, "private temporary path"),
        ):
            state = self.scan_with(scanner)

        self.assertRetryableInfrastructureFailure(
            state, scanner, "verification_unavailable"
        )

    def test_snapshot_write_enospc_is_retryable_infrastructure_failure(self):
        class NoSpaceSnapshot:
            def write(self, value):
                raise OSError(errno.ENOSPC, "private temporary path")

            def close(self):
                pass

        scanner = RecordingScanner()
        with patch(
            "apps.intake.management.commands.scan_quarantine.tempfile.SpooledTemporaryFile",
            return_value=NoSpaceSnapshot(),
        ):
            state = self.scan_with(scanner)

        self.assertRetryableInfrastructureFailure(
            state, scanner, "verification_unavailable"
        )

    @override_settings(SDIX_MAX_UPLOAD_BYTES=4)
    def test_size_limit_violation_remains_terminal_integrity_failure(self):
        scanner = RecordingScanner()

        state = self.scan_with(scanner)

        self.assert_integrity_failure(state, scanner, "size_limit_exceeded")

    def test_storage_verification_retry_exhaustion_is_bounded(self):
        event = ArtifactScanOutboxEvent.objects.get(artifact=self.artifact)
        event.worker_attempts = 2
        event.save(update_fields=["worker_attempts"])
        scanner = RecordingScanner()
        with patch.object(
            self.artifact.file.storage,
            "open",
            side_effect=OSError(errno.EIO, "private storage backend detail"),
        ):
            state = self.scan_with(scanner)

        self.assertEqual(state, Artifact.State.FAILED)
        self.assertEqual(scanner.contents, [])
        event.refresh_from_db()
        self.assertEqual(event.worker_attempts, 3)
        self.assertEqual(event.status, ArtifactScanOutboxEvent.Status.DEAD)
        self.assertEqual(
            event.last_error,
            "storage_verification_attempts_exhausted",
        )
        audit = AuditEvent.objects.get(
            event_type="artifact.scan.storage_verification_failed",
            target_id=str(self.artifact.pk),
        )
        self.assertEqual(audit.metadata["status"], "failed")
        self.assertNotIn("private storage backend detail", str(audit.metadata))

    def test_integrity_failure_cannot_transition_to_clean_or_approved(self):
        self.replace_stored_object(b"x" * len(self.raw))
        scanner = RecordingScanner()
        self.assert_integrity_failure(
            self.scan_with(scanner),
            scanner,
            "checksum_mismatch",
        )
        self.artifact.refresh_from_db()

        for state in (Artifact.State.CLEAN, Artifact.State.APPROVED):
            with self.subTest(state=state):
                self.artifact.state = state
                with self.assertRaises(ValidationError):
                    self.artifact.save(update_fields=["state", "updated_at"])

        self.artifact.refresh_from_db()
        self.assertEqual(self.artifact.state, Artifact.State.FAILED)

    def assert_integrity_failure(self, state, scanner, reason):
        self.assertEqual(state, Artifact.State.FAILED)
        self.assertEqual(scanner.contents, [])
        self.artifact.refresh_from_db()
        self.assertEqual(self.artifact.state, Artifact.State.FAILED)
        self.assertEqual(
            self.artifact.scan_details,
            {"error_type": "artifact_integrity_failure", "reason": reason},
        )
        outbox_event = ArtifactScanOutboxEvent.objects.get(artifact=self.artifact)
        self.assertEqual(outbox_event.status, ArtifactScanOutboxEvent.Status.DEAD)
        self.assertEqual(outbox_event.last_error, "artifact_integrity_failed")
        event = AuditEvent.objects.get(
            event_type="artifact.scan.integrity_failed",
            target_id=str(self.artifact.pk),
        )
        self.assertEqual(event.metadata["reason"], reason)
        self.assertNotIn(self.artifact.file.name, str(event.metadata))
        self.assertNotIn("private storage path", str(event.metadata))

    def assertRetryableInfrastructureFailure(self, state, scanner, reason):
        self.assertEqual(state, Artifact.State.FAILED)
        self.assertEqual(scanner.contents, [])
        self.artifact.refresh_from_db()
        self.assertEqual(self.artifact.state, Artifact.State.FAILED)
        self.assertEqual(
            self.artifact.scan_details,
            {
                "error_type": "artifact_storage_verification_failed",
                "reason": reason,
            },
        )
        outbox_event = ArtifactScanOutboxEvent.objects.get(artifact=self.artifact)
        self.assertEqual(outbox_event.status, ArtifactScanOutboxEvent.Status.PENDING)
        self.assertEqual(outbox_event.last_error, "storage_verification_failed")
        event = AuditEvent.objects.get(
            event_type="artifact.scan.storage_verification_retrying",
            target_id=str(self.artifact.pk),
        )
        self.assertEqual(event.metadata["status"], "retrying")
        self.assertEqual(event.metadata["reason"], reason)
        self.assertNotIn(self.artifact.file.name, str(event.metadata))
        self.assertNotIn("private", str(event.metadata))


class RecordingScanner:
    def __init__(self):
        self.contents = []

    def scan_stream(self, source, max_bytes):
        self.contents.append(source.read())
        return {
            "result": "clean",
            "response": "stream: OK",
            "bytes_scanned": len(self.contents[-1]),
        }

    def version(self):
        return "ClamAV test build"
