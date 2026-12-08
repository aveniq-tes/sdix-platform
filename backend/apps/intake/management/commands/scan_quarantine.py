import hashlib
import hmac
import os
import string
import tempfile
import time
import unicodedata
import uuid
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.audit.services import record_event
from apps.intake.models import Artifact, ArtifactScanOutboxEvent
from apps.intake.scanner import ClamAVScanner, ScannerUnavailable
from apps.intake.scan_policy import (
    DELIVERY_MAX_ATTEMPTS,
    RETRY_BASE_DELAY_SECONDS,
    RETRY_MAX_DELAY_SECONDS,
    WORKER_EXECUTION_LEASE,
    WORKER_MAX_ATTEMPTS,
)
from apps.organizations.models import Membership


class ArtifactIntegrityError(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class ArtifactStorageVerificationUnavailable(Exception):
    """A transient infrastructure failure, not an artifact integrity mismatch."""
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def get_executing_operator_username():
    """Return the OS-authenticated account name, never an environment claim."""
    try:
        if os.name == "nt":
            import ctypes

            username = ctypes.create_unicode_buffer(256)
            username_length = ctypes.c_ulong(len(username))
            if not ctypes.windll.advapi32.GetUserNameW(
                username, ctypes.byref(username_length)
            ):
                return None
            return username.value or None

        import pwd

        return pwd.getpwuid(os.getuid()).pw_name or None
    except (AttributeError, KeyError, OSError, TypeError, ValueError):
        return None


def _verified_artifact_snapshot(artifact, max_bytes):
    try:
        snapshot = tempfile.SpooledTemporaryFile(max_size=1024 * 1024, mode="w+b")
    except Exception as exc:
        raise ArtifactStorageVerificationUnavailable("verification_unavailable") from exc

    digest = hashlib.sha256()
    byte_count = 0
    try:
        if not isinstance(artifact.byte_size, int) or artifact.byte_size < 1:
            raise ArtifactIntegrityError("size_mismatch")
        if artifact.byte_size > max_bytes:
            raise ArtifactIntegrityError("size_limit_exceeded")
        expected_checksum = artifact.checksum_sha256
        if (
            not isinstance(expected_checksum, str)
            or len(expected_checksum) != 64
            or any(character not in string.hexdigits for character in expected_checksum)
        ):
            raise ArtifactIntegrityError("checksum_mismatch")

        try:
            source = artifact.file.open("rb")
            with source:
                while True:
                    chunk = source.read(1024 * 1024)
                    if not isinstance(chunk, bytes):
                        raise ArtifactStorageVerificationUnavailable("storage_read_failed")
                    if not chunk:
                        break
                    byte_count += len(chunk)
                    if byte_count > max_bytes:
                        raise ArtifactIntegrityError("size_limit_exceeded")
                    digest.update(chunk)
                    try:
                        if snapshot.write(chunk) != len(chunk):
                            raise ArtifactStorageVerificationUnavailable("verification_unavailable")
                    except ArtifactStorageVerificationUnavailable:
                        raise
                    except Exception as exc:
                        raise ArtifactStorageVerificationUnavailable("verification_unavailable") from exc
        except ArtifactStorageVerificationUnavailable:
            raise
        except ArtifactIntegrityError:
            raise
        except Exception as exc:
            raise ArtifactStorageVerificationUnavailable("storage_read_failed") from exc

        if byte_count != artifact.byte_size:
            raise ArtifactIntegrityError("size_mismatch")
        if not hmac.compare_digest(digest.hexdigest(), expected_checksum.lower()):
            raise ArtifactIntegrityError("checksum_mismatch")

        try:
            snapshot.seek(0)
        except Exception as exc:
            raise ArtifactStorageVerificationUnavailable("verification_unavailable") from exc
        return snapshot, {
            "storage_key": artifact.file.name,
            "sha256": digest.hexdigest(),
            "byte_size": byte_count,
        }
    except Exception:
        try:
            snapshot.close()
        except Exception:
            pass
        raise


def _retry_delay(attempt):
    return min(
        RETRY_BASE_DELAY_SECONDS * (2 ** max(0, attempt - 1)),
        RETRY_MAX_DELAY_SECONDS,
    )


def _current_state(artifact_id):
    return Artifact.objects.filter(pk=artifact_id).values_list("state", flat=True).first()


def _terminal_state(state):
    return state in {
        Artifact.State.CLEAN,
        Artifact.State.APPROVED,
        Artifact.State.REJECTED,
    }


def _clear_event_lease(event, clear_worker_start=False):
    event.lease_token = None
    event.lease_expires_at = None
    if clear_worker_start:
        event.worker_started_at = None


def _record_dead_letter(event, artifact, reason):
    record_event(
        organization=artifact.dataset_version.dataset.organization,
        actor=None,
        event_type="artifact.scan.dead_lettered",
        target_type="artifact",
        target_id=artifact.pk,
        metadata={
            "reason": reason,
            "worker_attempts": event.worker_attempts,
            "delivery_attempts": event.delivery_attempts,
            "broker_attempts": event.attempts,
        },
    )


def _owns_event_lease(event, token, now):
    return (
        event is not None
        and event.status == ArtifactScanOutboxEvent.Status.PUBLISHED
        and event.lease_token == token
        and event.lease_expires_at is not None
        and event.lease_expires_at > now
    )


def process_artifact(
    artifact_id,
    scanner=None,
    event_id=None,
    lease_token=None,
    manual=True,
    retry_failed=False,
):
    scanner = scanner or ClamAVScanner()
    token = uuid.UUID(str(lease_token)) if lease_token else None

    with transaction.atomic():
        now = timezone.now()
        event = None
        if event_id is not None:
            event = (
                ArtifactScanOutboxEvent.objects.select_for_update()
                .filter(
                    pk=event_id,
                    artifact_id=artifact_id,
                    status=ArtifactScanOutboxEvent.Status.PUBLISHED,
                    lease_token=token,
                    lease_expires_at__gt=now,
                )
                .first()
            )
            if event is None:
                return _current_state(artifact_id)
        elif not manual:
            return None
        else:
            event = (
                ArtifactScanOutboxEvent.objects.select_for_update()
                .filter(artifact_id=artifact_id)
                .first()
            )
        now = timezone.now()
        if event_id is not None and not _owns_event_lease(event, token, now):
            return _current_state(artifact_id)

        artifact = Artifact.objects.select_for_update().filter(pk=artifact_id).first()
        if artifact is None:
            return None

        # Upload-integrity failures are not malware-scan failures. Keep them
        # out of the manual --retry-failed path until an operator reviews them.
        if (
            artifact.state == Artifact.State.FAILED
            and (artifact.scan_details or {}).get("error_type") == "upload_recovery_failed"
        ):
            return artifact.state

        if _terminal_state(artifact.state):
            if event is not None:
                event.status = ArtifactScanOutboxEvent.Status.COMPLETED
                event.last_error = ""
                _clear_event_lease(event)
                event.save(
                    update_fields=["status", "last_error", "lease_token", "lease_expires_at"]
                )
            return artifact.state

        if artifact.state == Artifact.State.SCANNING:
            return artifact.state

        if artifact.state == Artifact.State.FAILED and not (
            event_id is not None or retry_failed
        ):
            return artifact.state

        if event is not None and event_id is None:
            if (
                event.status != ArtifactScanOutboxEvent.Status.PENDING
                or event.next_attempt_at > now
            ):
                return artifact.state
            if artifact.state == Artifact.State.FAILED and not retry_failed:
                return artifact.state

        if event is not None and event.worker_attempts >= WORKER_MAX_ATTEMPTS:
            event.status = ArtifactScanOutboxEvent.Status.DEAD
            event.last_error = "scan_attempts_exhausted"
            _clear_event_lease(event, clear_worker_start=True)
            event.save(
                update_fields=[
                    "status",
                    "last_error",
                    "lease_token",
                    "lease_expires_at",
                    "worker_started_at",
                ]
            )
            _record_dead_letter(event, artifact, "scan_attempts_exhausted")
            return artifact.state

        if artifact.state not in {Artifact.State.QUARANTINED, Artifact.State.FAILED}:
            return artifact.state

        if event is not None and event_id is None:
            token = uuid.uuid4()
            event.status = ArtifactScanOutboxEvent.Status.PUBLISHED
            event.published_at = now
            event.lease_token = token

        artifact.state = Artifact.State.SCANNING
        artifact.save(update_fields=["state", "updated_at"])

        if event is not None:
            event.worker_started_at = now
            event.lease_expires_at = now + WORKER_EXECUTION_LEASE
            event.worker_attempts += 1
            event.last_error = ""
            event.save(
                update_fields=[
                    "status",
                    "published_at",
                    "worker_started_at",
                    "lease_expires_at",
                    "lease_token",
                    "worker_attempts",
                    "last_error",
                ]
            )

    verified_metadata = None
    try:
        snapshot, verified_metadata = _verified_artifact_snapshot(
            artifact, settings.SDIX_MAX_UPLOAD_BYTES
        )
        with snapshot as verified_content:
            result = scanner.scan_stream(
                verified_content, settings.SDIX_MAX_UPLOAD_BYTES
            )
        new_state = (
            Artifact.State.CLEAN
            if result.get("result") == "clean"
            else Artifact.State.REJECTED
        )
        scanner_version = scanner.version()
        if not scanner_version or "ERROR" in scanner_version.upper():
            raise ScannerUnavailable("ClamAV version could not be verified.")

        with transaction.atomic():
            event = None
            if event_id is not None or token is not None:
                event = (
                    ArtifactScanOutboxEvent.objects.select_for_update()
                    .filter(pk=event_id)
                    .first()
                    if event_id is not None
                    else ArtifactScanOutboxEvent.objects.select_for_update()
                    .filter(artifact_id=artifact.pk)
                    .first()
                )
            artifact = Artifact.objects.select_for_update().get(pk=artifact.pk)
            if artifact.state != Artifact.State.SCANNING:
                return artifact.state
            if event is not None and not _owns_event_lease(event, token, timezone.now()):
                return artifact.state

            if verified_metadata is not None:
                if artifact.file.name != verified_metadata["storage_key"]:
                    raise ArtifactIntegrityError("storage_key_changed")
                if artifact.byte_size != verified_metadata["byte_size"]:
                    raise ArtifactIntegrityError("metadata_size_changed")
                if not hmac.compare_digest(
                    artifact.checksum_sha256.lower(),
                    verified_metadata["sha256"],
                ):
                    raise ArtifactIntegrityError("metadata_checksum_changed")

            artifact.state = new_state
            artifact.scanner_name = "ClamAV"
            artifact.scanner_version = scanner_version[:80]
            artifact.scan_details = {
                "response": str(result.get("response", ""))[:500],
                "bytes_scanned": result.get("bytes_scanned", 0),
                "result": result.get("result"),
                "sha256": verified_metadata["sha256"] if verified_metadata is not None else "",
            }
            artifact.save(
                update_fields=[
                    "state",
                    "scanner_name",
                    "scanner_version",
                    "scan_details",
                    "updated_at",
                ]
            )
            if event is not None:
                event.status = ArtifactScanOutboxEvent.Status.COMPLETED
                event.last_error = ""
                _clear_event_lease(event)
                event.save(
                    update_fields=[
                        "status",
                        "last_error",
                        "lease_token",
                        "lease_expires_at",
                    ]
                )
            record_event(
                organization=artifact.dataset_version.dataset.organization,
                actor=None,
                event_type="artifact.scan.completed",
                target_type="artifact",
                target_id=artifact.pk,
                metadata={"status": new_state},
            )
        return new_state
    except ArtifactStorageVerificationUnavailable as exc:
        with transaction.atomic():
            event = None
            if event_id is not None:
                event = (
                    ArtifactScanOutboxEvent.objects.select_for_update()
                    .filter(pk=event_id, artifact_id=artifact_id)
                    .first()
                )
            elif token is not None:
                event = (
                    ArtifactScanOutboxEvent.objects.select_for_update()
                    .filter(artifact_id=artifact_id)
                    .first()
                )
            artifact = Artifact.objects.select_for_update().filter(pk=artifact_id).first()
            if artifact is None:
                return None
            if artifact.state != Artifact.State.SCANNING:
                return artifact.state
            if event is not None and not _owns_event_lease(event, token, timezone.now()):
                return artifact.state

            will_retry = (
                event is not None
                and event.worker_attempts < WORKER_MAX_ATTEMPTS
            )
            artifact.state = Artifact.State.FAILED
            artifact.scanner_name = ""
            artifact.scanner_version = ""
            artifact.scan_details = {
                "error_type": "artifact_storage_verification_failed",
                "reason": exc.reason,
            }
            artifact.save(
                update_fields=[
                    "state",
                    "scanner_name",
                    "scanner_version",
                    "scan_details",
                    "updated_at",
                ]
            )
            record_event(
                organization=artifact.dataset_version.dataset.organization,
                actor=None,
                event_type=(
                    "artifact.scan.storage_verification_retrying"
                    if will_retry
                    else "artifact.scan.storage_verification_failed"
                ),
                target_type="artifact",
                target_id=artifact.pk,
                metadata={
                    "status": "retrying" if will_retry else "failed",
                    "reason": exc.reason,
                },
            )
            if event is not None:
                event.last_error = "storage_verification_failed"
                _clear_event_lease(event, clear_worker_start=True)
                if event.worker_attempts >= WORKER_MAX_ATTEMPTS:
                    event.status = ArtifactScanOutboxEvent.Status.DEAD
                    event.last_error = "storage_verification_attempts_exhausted"
                else:
                    event.status = ArtifactScanOutboxEvent.Status.PENDING
                    event.next_attempt_at = timezone.now() + timedelta(
                        seconds=_retry_delay(event.worker_attempts)
                    )
                event.save(
                    update_fields=[
                        "status",
                        "last_error",
                        "next_attempt_at",
                        "lease_token",
                        "lease_expires_at",
                        "worker_started_at",
                    ]
                )
                if event.status == ArtifactScanOutboxEvent.Status.DEAD:
                    _record_dead_letter(
                        event,
                        artifact,
                        "storage_verification_attempts_exhausted",
                    )
        return Artifact.State.FAILED
    except ArtifactIntegrityError as exc:
        with transaction.atomic():
            event = None
            if event_id is not None:
                event = (
                    ArtifactScanOutboxEvent.objects.select_for_update()
                    .filter(pk=event_id, artifact_id=artifact_id)
                    .first()
                )
            elif token is not None:
                event = (
                    ArtifactScanOutboxEvent.objects.select_for_update()
                    .filter(artifact_id=artifact_id)
                    .first()
                )
            artifact = Artifact.objects.select_for_update().filter(pk=artifact_id).first()
            if artifact is None:
                return None
            if artifact.state != Artifact.State.SCANNING:
                return artifact.state
            if event is not None and not _owns_event_lease(event, token, timezone.now()):
                return artifact.state

            artifact.state = Artifact.State.FAILED
            artifact.scanner_name = ""
            artifact.scanner_version = ""
            artifact.scan_details = {
                "error_type": "artifact_integrity_failure",
                "reason": exc.reason,
            }
            artifact.save(
                update_fields=[
                    "state",
                    "scanner_name",
                    "scanner_version",
                    "scan_details",
                    "updated_at",
                ]
            )
            record_event(
                organization=artifact.dataset_version.dataset.organization,
                actor=None,
                event_type="artifact.scan.integrity_failed",
                target_type="artifact",
                target_id=artifact.pk,
                metadata={"status": "failed", "reason": exc.reason},
            )
            if event is not None:
                event.status = ArtifactScanOutboxEvent.Status.DEAD
                event.last_error = "artifact_integrity_failed"
                _clear_event_lease(event, clear_worker_start=True)
                event.save(
                    update_fields=[
                        "status",
                        "last_error",
                        "lease_token",
                        "lease_expires_at",
                        "worker_started_at",
                    ]
                )
        return Artifact.State.FAILED
    except (ScannerUnavailable, OSError, ValueError) as exc:
        with transaction.atomic():
            event = None
            if event_id is not None:
                event = (
                    ArtifactScanOutboxEvent.objects.select_for_update()
                    .filter(pk=event_id)
                    .first()
                )
            elif token is not None:
                event = (
                    ArtifactScanOutboxEvent.objects.select_for_update()
                    .filter(artifact_id=artifact_id)
                    .first()
                )
            artifact = Artifact.objects.select_for_update().filter(pk=artifact_id).first()
            if artifact is None:
                return None
            if artifact.state != Artifact.State.SCANNING:
                return artifact.state
            if event is not None and not _owns_event_lease(event, token, timezone.now()):
                return artifact.state

            artifact.state = Artifact.State.FAILED
            artifact.scanner_name = "ClamAV"
            artifact.scan_details = {"error_type": type(exc).__name__}
            artifact.save(
                update_fields=["state", "scanner_name", "scan_details", "updated_at"]
            )
            record_event(
                organization=artifact.dataset_version.dataset.organization,
                actor=None,
                event_type="artifact.scan.failed",
                target_type="artifact",
                target_id=artifact.pk,
                metadata={"status": "failed"},
            )
            if event is not None:
                event.last_error = "scan_execution_failed"
                _clear_event_lease(event, clear_worker_start=True)
                if event.worker_attempts >= WORKER_MAX_ATTEMPTS:
                    event.status = ArtifactScanOutboxEvent.Status.DEAD
                    event.last_error = "scan_attempts_exhausted"
                else:
                    event.status = ArtifactScanOutboxEvent.Status.PENDING
                    event.next_attempt_at = timezone.now() + timedelta(
                        seconds=_retry_delay(event.worker_attempts)
                    )
                event.save(
                    update_fields=[
                        "status",
                        "last_error",
                        "next_attempt_at",
                        "lease_token",
                        "lease_expires_at",
                        "worker_started_at",
                    ]
                )
                if event.status == ArtifactScanOutboxEvent.Status.DEAD:
                    _record_dead_letter(event, artifact, "scan_attempts_exhausted")
        return Artifact.State.FAILED


def recover_stale_scans(stale_minutes=15, batch_size=100):
    now = timezone.now()
    cutoff = now - timedelta(minutes=max(1, stale_minutes))
    expired = Q(lease_expires_at__lte=now) | Q(
        lease_expires_at__isnull=True,
        worker_started_at__lte=cutoff,
    ) | Q(
        lease_expires_at__isnull=True,
        worker_started_at__isnull=True,
        published_at__lte=cutoff,
    ) | Q(
        lease_expires_at__isnull=True,
        worker_started_at__isnull=True,
        published_at__isnull=True,
        created_at__lte=cutoff,
    )
    event_ids = list(
        ArtifactScanOutboxEvent.objects.filter(
            status=ArtifactScanOutboxEvent.Status.PUBLISHED
        )
        .filter(expired)
        .order_by("lease_expires_at", "created_at")
        .values_list("pk", flat=True)[:max(1, min(int(batch_size), 1000))]
    )
    recovered = 0

    for event_id in event_ids:
        with transaction.atomic():
            event = (
                ArtifactScanOutboxEvent.objects.select_for_update()
                .filter(pk=event_id, status=ArtifactScanOutboxEvent.Status.PUBLISHED)
                .filter(expired)
                .first()
            )
            if event is None:
                continue
            artifact = Artifact.objects.select_for_update().get(pk=event.artifact_id)

            if _terminal_state(artifact.state):
                event.status = ArtifactScanOutboxEvent.Status.COMPLETED
                event.last_error = ""
                _clear_event_lease(event)
                event.save(
                    update_fields=["status", "last_error", "lease_token", "lease_expires_at"]
                )
                recovered += 1
                continue

            if artifact.state == Artifact.State.SCANNING:
                artifact.state = Artifact.State.FAILED
                artifact.scan_details = {"error_type": "stale_worker_recovery"}
                artifact.save(update_fields=["state", "scan_details", "updated_at"])
                record_event(
                    organization=artifact.dataset_version.dataset.organization,
                    actor=None,
                    event_type="artifact.scan.failed",
                    target_type="artifact",
                    target_id=artifact.pk,
                    metadata={"status": "failed", "reason": "stale_worker_recovery"},
                )
                if event.worker_attempts == 0:
                    event.worker_attempts = 1
                if event.worker_attempts >= WORKER_MAX_ATTEMPTS:
                    event.status = ArtifactScanOutboxEvent.Status.DEAD
                    event.last_error = "scan_attempts_exhausted"
                else:
                    event.status = ArtifactScanOutboxEvent.Status.PENDING
                    event.last_error = "stale_scan_recovered"
                    event.next_attempt_at = timezone.now() + timedelta(
                        seconds=_retry_delay(event.worker_attempts)
                    )
            elif artifact.state == Artifact.State.QUARANTINED:
                event.delivery_attempts += 1
                if event.delivery_attempts >= DELIVERY_MAX_ATTEMPTS:
                    event.status = ArtifactScanOutboxEvent.Status.DEAD
                    event.last_error = "worker_start_attempts_exhausted"
                else:
                    event.status = ArtifactScanOutboxEvent.Status.PENDING
                    event.last_error = "worker_never_started"
                    event.next_attempt_at = timezone.now() + timedelta(
                        seconds=_retry_delay(event.delivery_attempts)
                    )
            else:
                event.status = ArtifactScanOutboxEvent.Status.DEAD
                event.last_error = "failed_artifact_requires_operator"

            _clear_event_lease(event, clear_worker_start=True)
            event.save(
                update_fields=[
                    "status",
                    "worker_attempts",
                    "delivery_attempts",
                    "next_attempt_at",
                    "last_error",
                    "lease_token",
                    "lease_expires_at",
                    "worker_started_at",
                ]
            )
            if event.status == ArtifactScanOutboxEvent.Status.DEAD:
                _record_dead_letter(event, artifact, event.last_error)
            recovered += 1

    # Older deployments could have left an artifact in SCANNING before the
    # outbox existed. Recover only rows older than the stale cutoff and only
    # when no event exists; a live legacy worker therefore gets a grace period.
    orphaned_scanning_ids = list(
        Artifact.objects.filter(
            state=Artifact.State.SCANNING,
            updated_at__lte=cutoff,
            scan_outbox_event__isnull=True,
        )
        .order_by("updated_at", "pk")
        .values_list("pk", flat=True)[:max(1, min(int(batch_size), 1000))]
    )
    for artifact_id in orphaned_scanning_ids:
        with transaction.atomic():
            artifact = (
                Artifact.objects.select_for_update()
                .filter(
                    pk=artifact_id,
                    state=Artifact.State.SCANNING,
                    updated_at__lte=cutoff,
                )
                .first()
            )
            if artifact is None:
                continue
            # Do not put the reverse one-to-one NULL predicate in the
            # SELECT FOR UPDATE query: PostgreSQL cannot lock the nullable
            # side of that outer join. The artifact row is locked first, then
            # event existence is checked independently inside the transaction.
            if ArtifactScanOutboxEvent.objects.filter(artifact_id=artifact_id).exists():
                continue
            artifact.state = Artifact.State.FAILED
            artifact.scan_details = {"error_type": "legacy_stale_scan_recovery"}
            artifact.save(update_fields=["state", "scan_details", "updated_at"])
            event = ArtifactScanOutboxEvent.objects.create(
                artifact=artifact,
                worker_attempts=1,
                next_attempt_at=timezone.now(),
                last_error="legacy_stale_scan_recovered",
            )
            record_event(
                organization=artifact.dataset_version.dataset.organization,
                actor=None,
                event_type="artifact.scan.failed",
                target_type="artifact",
                target_id=artifact.pk,
                metadata={
                    "status": "failed",
                    "reason": "legacy_stale_scan_recovery",
                    "outbox_event_id": str(event.pk),
                },
            )
            recovered += 1
    return recovered


def _contains_dangerous_formatting(value):
    return any(
        unicodedata.category(character).startswith("C")
        for character in value
    )


def rearm_dead_event(event_id, reason, ticket=None, asserted_operator=None):
    reason = str(reason or "").strip()
    ticket = str(ticket or "").strip()
    if not ticket:
        ticket = None
    asserted_operator = str(asserted_operator or "").strip() or None
    if (
        not reason
        or len(reason) > 120
        or _contains_dangerous_formatting(reason)
        or (ticket is not None and (
            len(ticket) > 120
            or _contains_dangerous_formatting(ticket)
        ))
    ):
        raise CommandError(
            "A plain-text reason of at most 120 characters is required; "
            "ticket references must be plain text of at most 120 characters."
        )
    try:
        event_id = uuid.UUID(str(event_id))
    except (TypeError, ValueError, AttributeError) as exc:
        raise CommandError("A valid dead scan event ID is required.") from exc

    executing_username = get_executing_operator_username()
    if executing_username:
        executing_username = executing_username.strip() or None
    user_model = get_user_model()
    denial_reason = None
    rearmed_event = None
    with transaction.atomic():
        event = (
            ArtifactScanOutboxEvent.objects.select_for_update()
            .filter(pk=event_id)
            .first()
        )
        artifact = (
            Artifact.objects.select_for_update().filter(pk=event.artifact_id).first()
            if event is not None
            else None
        )

        if event is None or artifact is None:
            denial_reason = "event_unavailable"
        elif event.status != ArtifactScanOutboxEvent.Status.DEAD:
            denial_reason = "event_not_dead"
        elif artifact.state not in {
            Artifact.State.QUARANTINED,
            Artifact.State.FAILED,
        }:
            denial_reason = "artifact_state_not_rearmable"
        elif not executing_username:
            denial_reason = "executing_identity_unavailable"
        elif asserted_operator and asserted_operator != executing_username:
            denial_reason = "operator_assertion_mismatch"
        else:
            executing_user = user_model._default_manager.filter(
                **{
                    user_model.USERNAME_FIELD: executing_username,
                    "is_active": True,
                }
            ).first()
            membership = None
            if executing_user is not None:
                membership = (
                    Membership.objects.select_for_update(of=("self",))
                    .filter(
                        organization_id=artifact.dataset_version.dataset.organization_id,
                        user_id=executing_user.pk,
                        role=Membership.Role.OWNER,
                        is_active=True,
                    )
                    .first()
                )
            if membership is None:
                denial_reason = "executing_identity_not_active_owner"

        if denial_reason:
            if artifact is not None:
                record_event(
                    organization=artifact.dataset_version.dataset.organization,
                    actor=None,
                    event_type="artifact.scan.dead_letter_rearm_denied",
                    target_type="artifact",
                    target_id=artifact.pk,
                    metadata={
                        "status": "denied",
                        "reason": denial_reason,
                        "service_identity": executing_username,
                        "ticket": ticket,
                    },
                )
        else:
            previous_attempts = {
                "previous_broker_attempts": event.attempts,
                "previous_delivery_attempts": event.delivery_attempts,
                "previous_worker_attempts": event.worker_attempts,
                "previous_last_error": event.last_error,
            }
            event.status = ArtifactScanOutboxEvent.Status.PENDING
            event.attempts = 0
            event.delivery_attempts = 0
            event.worker_attempts = 0
            event.next_attempt_at = timezone.now()
            event.published_at = None
            event.last_error = "operator_retry_requested"
            _clear_event_lease(event, clear_worker_start=True)
            event.save(
                update_fields=[
                    "status",
                    "attempts",
                    "delivery_attempts",
                    "worker_attempts",
                    "next_attempt_at",
                    "published_at",
                    "last_error",
                    "lease_token",
                    "lease_expires_at",
                    "worker_started_at",
                ]
            )
            record_event(
                organization=artifact.dataset_version.dataset.organization,
                actor=executing_user,
                event_type="artifact.scan.dead_letter_rearmed",
                target_type="artifact",
                target_id=artifact.pk,
                metadata={
                    "reason": reason,
                    "operator": executing_username,
                    "service_identity": executing_username,
                    "ticket": ticket,
                    **previous_attempts,
                },
            )
            rearmed_event = event

    if denial_reason:
        raise CommandError("Dead scan event could not be re-armed.")
    return rearmed_event


class Command(BaseCommand):
    help = "Scan private quarantine artifacts using ClamAV. Fails closed."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Process one batch and exit.")
        parser.add_argument("--batch-size", type=int, default=10)
        parser.add_argument("--poll-seconds", type=float, default=5)
        retry_group = parser.add_mutually_exclusive_group()
        retry_group.add_argument(
            "--retry-failed",
            action="store_true",
            help="Retry artifacts in failed state under the existing event policy.",
        )
        retry_group.add_argument(
            "--rearm-dead-event",
            metavar="EVENT_ID",
            help="Re-arm one dead event after owner authorization and review.",
        )
        parser.add_argument(
            "--operator",
            help="Optional identity assertion; it must match the executing OS account.",
        )
        parser.add_argument("--reason", help="Plain-text reason for an explicit re-arm.")
        parser.add_argument(
            "--ticket",
            help="Optional operational ticket or incident reference.",
        )
        parser.add_argument("--stale-minutes", type=int, default=15)

    def handle(self, *args, **options):
        if options["rearm_dead_event"] is not None:
            rearm_dead_event(
                options["rearm_dead_event"],
                options["reason"],
                options["ticket"],
                asserted_operator=options["operator"],
            )
            self.stdout.write("Dead scan event re-armed.")
            return
        if any(options[name] is not None for name in ("operator", "reason", "ticket")):
            raise CommandError(
                "--operator, --reason, and --ticket require --rearm-dead-event."
            )

        batch = max(1, min(options["batch_size"], 100))
        while True:
            recovered = recover_stale_scans(options["stale_minutes"])
            if recovered:
                self.stdout.write(f"Recovered {recovered} stale scans.")
            states = [Artifact.State.QUARANTINED]
            if options["retry_failed"]:
                states.append(Artifact.State.FAILED)
            ids = list(
                Artifact.objects.filter(state__in=states)
                .order_by("created_at")
                .values_list("pk", flat=True)[:batch]
            )
            if not ids:
                if options["once"]:
                    self.stdout.write("No quarantine artifacts to scan.")
                    return
                time.sleep(max(1, options["poll_seconds"]))
                continue
            for artifact_id in ids:
                state = process_artifact(
                    artifact_id,
                    manual=True,
                    retry_failed=options["retry_failed"],
                )
                self.stdout.write(f"{artifact_id}: {state}")
            if options["once"]:
                return
