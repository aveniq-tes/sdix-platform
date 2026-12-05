import time
import uuid
from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand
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


def _rearm_dead_event(event, artifact):
    if event.status != ArtifactScanOutboxEvent.Status.DEAD:
        return
    event.status = ArtifactScanOutboxEvent.Status.PENDING
    event.worker_attempts = 0
    event.delivery_attempts = 0
    event.next_attempt_at = timezone.now()
    event.last_error = "operator_retry_requested"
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
    record_event(
        organization=artifact.dataset_version.dataset.organization,
        actor=None,
        event_type="artifact.scan.retry_requested",
        target_type="artifact",
        target_id=artifact.pk,
        metadata={"source": "explicit_operator_retry"},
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
    now = timezone.now()
    token = uuid.UUID(str(lease_token)) if lease_token else None

    with transaction.atomic():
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

        artifact = Artifact.objects.select_for_update().filter(pk=artifact_id).first()
        if artifact is None:
            return None

        # Upload-integrity failures are not malware-scan failures. Keep them
        # out of the manual --retry-failed path until an operator reviews them.
        if (
            artifact.state == Artifact.State.FAILED
            and artifact.scan_details.get("error_type") == "upload_recovery_failed"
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
            if event.status == ArtifactScanOutboxEvent.Status.DEAD and retry_failed:
                _rearm_dead_event(event, artifact)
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

    try:
        with artifact.file.open("rb") as source:
            result = scanner.scan_stream(source, settings.SDIX_MAX_UPLOAD_BYTES)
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

            artifact.state = new_state
            artifact.scanner_name = "ClamAV"
            artifact.scanner_version = scanner_version[:80]
            artifact.scan_details = {
                "response": str(result.get("response", ""))[:500],
                "bytes_scanned": result.get("bytes_scanned", 0),
                "result": result.get("result"),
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

class Command(BaseCommand):
    help = "Scan private quarantine artifacts using ClamAV. Fails closed."

    def add_arguments(self,parser):
        parser.add_argument('--once',action='store_true',help='Process one batch and exit.')
        parser.add_argument('--batch-size',type=int,default=10)
        parser.add_argument('--poll-seconds',type=float,default=5)
        parser.add_argument('--retry-failed',action='store_true',help='Retry artifacts in failed state.')
        parser.add_argument('--stale-minutes',type=int,default=15)
    def handle(self,*args,**options):
        batch=max(1,min(options['batch_size'],100))
        while True:
            recovered=recover_stale_scans(options['stale_minutes'])
            if recovered:
                self.stdout.write(f'Recovered {recovered} stale scans.')
            states=[Artifact.State.QUARANTINED]
            if options['retry_failed']:
                states.append(Artifact.State.FAILED)
            ids=list(Artifact.objects.filter(state__in=states).order_by('created_at').values_list('pk',flat=True)[:batch])
            if not ids:
                if options['once']:
                    self.stdout.write('No quarantine artifacts to scan.')
                    return
                time.sleep(max(1,options['poll_seconds']))
                continue
            for artifact_id in ids:
                state = process_artifact(
                    artifact_id,
                    manual=True,
                    retry_failed=options["retry_failed"],
                )
                self.stdout.write(f'{artifact_id}: {state}')
            if options['once']:
                return
