"""Bounded, deterministic transformation services for tabular artifacts."""

import csv
import hashlib
import io
import json
import logging
import uuid
from datetime import timedelta

from django.core.files.base import ContentFile
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from apps.audit.services import record_event
from apps.datasets.models import Dataset, DatasetVersion
from apps.intake.models import Artifact, ArtifactScanOutboxEvent
from apps.intake.integrity import verify_artifact_content
from apps.intake.storage import quarantine_storage
from apps.inspection.models import InspectionRun
from apps.lineage.models import LineageEvent, LineageEventDataset, LineageDatasetNode
from apps.organizations.models import Membership
from apps.policy.models import AccessGrant
from apps.policy.services import evaluate_access, simulate_access
from apps.readiness.services import create_assessment_record

from .models import (
    TransformationApproval,
    TransformationExecution,
    TransformationOutboxEvent,
    TransformationProposal,
    TransformationStorageObject,
    TransformationVerification,
)

logger = logging.getLogger(__name__)

TRANSFORMER_VERSION = "sdix-csv-transformer-0.1.0"
MAX_BYTES = 20 * 1024 * 1024
MAX_ROWS = 25_000
MAX_COLUMNS = 100
MAX_ATTEMPTS = 3
LEASE_DURATION = timedelta(minutes=10)
EXECUTION_ROLES = {Membership.Role.OWNER, Membership.Role.ADMIN, Membership.Role.MEMBER}


class TransformationError(Exception):
    """A sanitized, stable error code suitable for API and audit records."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _canonical_digest(value):
    return _digest(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))


def preview_tabular_transformation(*, artifact, operation, parameters=None, expected_checksum=None, expected_storage_key=None):
    """Verify and parse one bounded CSV snapshot; return bytes and safe metrics."""
    if operation != TransformationProposal.Operation.DROP_EXACT_DUPLICATE_ROWS:
        raise TransformationError("unsupported_operation")
    if parameters not in (None, {}):
        raise TransformationError("invalid_parameters")
    if artifact.state != Artifact.State.CLEAN or artifact.scan_details.get("result") != "clean":
        raise TransformationError("source_artifact_not_clean")
    if artifact.detected_format != "csv":
        raise TransformationError("unsupported_source_format")
    if expected_storage_key is not None and artifact.file.name != expected_storage_key:
        raise TransformationError("source_storage_key_changed")
    if artifact.byte_size > MAX_BYTES:
        raise TransformationError("source_size_limit_exceeded")

    try:
        with artifact.file.open("rb") as source:
            source_bytes = source.read(MAX_BYTES + 1)
    except Exception as exc:
        raise TransformationError("source_read_failed") from exc
    if len(source_bytes) > MAX_BYTES:
        raise TransformationError("source_size_limit_exceeded")
    checksum = _digest(source_bytes)
    if len(source_bytes) != artifact.byte_size or checksum != artifact.checksum_sha256:
        raise TransformationError("source_integrity_failed")
    if expected_checksum and checksum != expected_checksum:
        raise TransformationError("source_version_changed")

    try:
        text = source_bytes.decode("utf-8-sig")
        reader = csv.reader(io.StringIO(text, newline=""), strict=True)
        columns = next(reader, None)
        if not columns or len(columns) > MAX_COLUMNS:
            raise TransformationError("invalid_csv_schema")
        rows = []
        seen = set()
        duplicates = 0
        for row in reader:
            if len(rows) >= MAX_ROWS:
                raise TransformationError("source_record_limit_exceeded")
            if len(row) != len(columns):
                raise TransformationError("inconsistent_csv_row_width")
            key = tuple(row)
            if key in seen:
                duplicates += 1
            else:
                seen.add(key)
                rows.append(row)
    except TransformationError:
        raise
    except (UnicodeDecodeError, csv.Error, StopIteration) as exc:
        raise TransformationError("invalid_csv") from exc

    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(columns)
    writer.writerows(rows)
    output_bytes = output.getvalue().encode("utf-8")
    safe_preview = {
        "transformer_version": TRANSFORMER_VERSION,
        "format": "csv",
        "row_count_before": len(rows) + duplicates,
        "row_count_after": len(rows),
        "duplicate_rows_removed": duplicates,
        "column_count": len(columns),
        "schema": [{"name": str(name)[:128]} for name in columns],
    }
    impact = {
        "input_bytes": len(source_bytes),
        "output_bytes": len(output_bytes),
        "rows_removed": duplicates,
        "source_sha256": checksum,
        "output_sha256": _digest(output_bytes),
    }
    return {
        "output_bytes": output_bytes,
        "source_sha256": checksum,
        "output_sha256": impact["output_sha256"],
        "preview": safe_preview,
        "impact": impact,
    }


@transaction.atomic
def create_proposal(*, organization, dataset, source_version, source_inspection,
                    source_artifact, actor, findings, evidence, purpose):
    result = preview_tabular_transformation(
        artifact=source_artifact,
        operation=TransformationProposal.Operation.DROP_EXACT_DUPLICATE_ROWS,
        expected_checksum=source_version.checksum_sha256,
        expected_storage_key=source_artifact.file.name,
    )
    if result["preview"]["duplicate_rows_removed"] < 1:
        raise TransformationError("no_duplicate_rows")
    policy_preview = simulate_access(
        actor=actor,
        dataset=dataset,
        action=AccessGrant.Action.TRANSFORM,
        purpose=purpose,
        dataset_version=source_version,
    )
    operation = {
        "operation": TransformationProposal.Operation.DROP_EXACT_DUPLICATE_ROWS,
        "parameters": {},
        "target_scope": {"kind": "entire_dataset"},
        "transformer_version": TRANSFORMER_VERSION,
    }
    proposal = TransformationProposal.objects.create(
        organization=organization,
        dataset=dataset,
        source_version=source_version,
        source_inspection=source_inspection,
        source_artifact=source_artifact,
        source_storage_key=source_artifact.file.name,
        created_by=actor,
        operation=operation["operation"],
        parameters={},
        target_scope=operation["target_scope"],
        purpose=purpose,
        risk=TransformationProposal.Risk.MEDIUM,
        source_checksum_sha256=result["source_sha256"],
        operation_sha256=_canonical_digest(operation),
        preview_sha256=_canonical_digest(result["preview"]),
        preview=result["preview"],
        impact={**result["impact"], "policy_preview": {
            "allowed": policy_preview["allowed"],
            "reason_code": policy_preview["reason_code"],
            "policy_version": policy_preview["policy_version"],
        }},
    )
    proposal.findings.set(findings)
    proposal.evidence.set(evidence)
    proposal.links_sealed = True
    proposal.save(update_fields=["links_sealed"])
    record_event(
        organization=organization,
        actor=actor,
        event_type="transformation.proposed",
        target_type="transformation_proposal",
        target_id=proposal.pk,
        metadata={"status": proposal.status, "operation": proposal.operation, "risk": proposal.risk},
    )
    return proposal


@transaction.atomic
def decide_proposal(*, proposal, actor, decision, rationale, request=None):
    locked = TransformationProposal.objects.select_for_update().select_related(
        "organization", "dataset", "source_version", "created_by"
    ).get(pk=proposal.pk)
    if locked.status != TransformationProposal.Status.PROPOSED:
        raise TransformationError("proposal_not_decidable")
    if hasattr(locked, "approval"):
        raise TransformationError("proposal_already_decided")
    approval = TransformationApproval.objects.create(
        proposal=locked,
        decision=decision,
        reviewer=actor,
        rationale=rationale,
    )
    record_event(
        organization=locked.organization,
        actor=actor,
        event_type="transformation.approved" if decision == TransformationApproval.Decision.APPROVED else "transformation.rejected",
        target_type="transformation_approval",
        target_id=approval.pk,
        request=request,
        metadata={"status": decision},
    )
    return approval


@transaction.atomic
def queue_execution(*, proposal, actor, request=None):
    locked = TransformationProposal.objects.select_for_update().select_related(
        "organization", "dataset", "source_version", "source_artifact"
    ).get(pk=proposal.pk)
    if locked.status != TransformationProposal.Status.PROPOSED:
        raise TransformationError("proposal_not_executable")
    if not hasattr(locked, "approval") or locked.approval.decision != TransformationApproval.Decision.APPROVED:
        raise TransformationError("approval_required")
    if not locked.links_sealed:
        raise TransformationError("proposal_evidence_unsealed")
    if hasattr(locked, "execution"):
        raise TransformationError("execution_already_exists")
    if locked.source_version.checksum_sha256 != locked.source_checksum_sha256:
        raise TransformationError("source_version_changed")

    try:
        preview_tabular_transformation(
            artifact=locked.source_artifact,
            operation=locked.operation,
            parameters=locked.parameters,
            expected_checksum=locked.source_checksum_sha256,
            expected_storage_key=locked.source_storage_key,
        )
    except TransformationError:
        raise

    decision = evaluate_access(
        actor=actor,
        dataset=locked.dataset,
        action=AccessGrant.Action.TRANSFORM,
        purpose=locked.purpose,
        dataset_version=locked.source_version,
        request=request,
    )
    if not decision.allowed:
        return None, decision

    before = create_assessment_record(
        version=locked.source_version,
        actor=actor,
        subject=actor,
        purpose=locked.purpose,
        declared_context={"transformation_proposal_id": str(locked.pk), "stage": "before"},
    )
    record_event(
        organization=locked.organization,
        actor=actor,
        event_type="readiness.assessed",
        target_type="readiness_assessment",
        target_id=before.pk,
        request=request,
        metadata={"status": before.outcome, "source_version_id": str(locked.source_version_id)},
    )
    execution = TransformationExecution.objects.create(
        proposal=locked,
        requested_by=actor,
        policy_decision=decision,
    )
    TransformationVerification.objects.create(execution=execution, before_readiness=before)
    outbox = TransformationOutboxEvent.objects.create(
        execution=execution,
        next_attempt_at=timezone.now(),
    )
    record_event(
        organization=locked.organization,
        actor=actor,
        event_type="transformation.queued",
        target_type="transformation_execution",
        target_id=execution.pk,
        request=request,
        metadata={"status": execution.state, "operation": locked.operation},
    )

    def dispatch_after_commit():
        try:
            from .tasks import dispatch_transformation_outbox_task
            dispatch_transformation_outbox_task.apply_async()
        except Exception:
            # The durable outbox is also swept by Celery Beat.
            logger.error("Transformation outbox dispatch scheduling failed for event %s", outbox.pk)

    transaction.on_commit(dispatch_after_commit)
    return execution, decision


def _claim_execution(execution_id):
    now = timezone.now()
    with transaction.atomic():
        execution = TransformationExecution.objects.select_for_update().select_related(
            "proposal__organization", "proposal__dataset", "proposal__source_version",
            "proposal__source_artifact", "proposal__created_by", "requested_by",
        ).filter(pk=execution_id).first()
        if execution is None:
            return None, None, "missing"
        if execution.state in {TransformationExecution.State.SUCCEEDED, TransformationExecution.State.FAILED}:
            return execution, None, execution.state
        if execution.state == TransformationExecution.State.RUNNING and execution.lease_expires_at and execution.lease_expires_at > now:
            return execution, None, "running"
        if execution.attempt_count >= MAX_ATTEMPTS:
            execution.state = TransformationExecution.State.FAILED
            execution.error_code = "worker_retry_limit_exceeded"
            execution.finished_at = now
            execution.lease_token = None
            execution.lease_expires_at = None
            execution.save(update_fields=["state", "error_code", "finished_at", "lease_token", "lease_expires_at"])
            record_event(
                organization=execution.proposal.organization,
                actor=execution.requested_by,
                event_type="transformation.execution.failed",
                target_type="transformation_execution",
                target_id=execution.pk,
                metadata={"status": execution.state, "reason": execution.error_code},
            )
            return execution, None, execution.state
        if not hasattr(execution.proposal, "approval") or execution.proposal.approval.decision != TransformationApproval.Decision.APPROVED:
            execution.state = TransformationExecution.State.FAILED
            execution.error_code = "approval_missing"
            execution.finished_at = now
            execution.save(update_fields=["state", "error_code", "finished_at"])
            record_event(
                organization=execution.proposal.organization,
                actor=execution.requested_by,
                event_type="transformation.execution.failed",
                target_type="transformation_execution",
                target_id=execution.pk,
                metadata={"status": execution.state, "reason": execution.error_code},
            )
            return execution, None, execution.state
        lease_token = uuid.uuid4()
        execution.state = TransformationExecution.State.RUNNING
        execution.attempt_count += 1
        execution.started_at = now
        execution.finished_at = None
        execution.error_code = ""
        execution.lease_token = lease_token
        execution.lease_expires_at = now + LEASE_DURATION
        execution.save(update_fields=[
            "state", "attempt_count", "started_at", "finished_at", "error_code",
            "lease_token", "lease_expires_at",
        ])
        TransformationOutboxEvent.objects.filter(execution=execution).exclude(
            status=TransformationOutboxEvent.Status.CONSUMED
        ).update(status=TransformationOutboxEvent.Status.CONSUMED)
        record_event(
            organization=execution.proposal.organization,
            actor=execution.requested_by,
            event_type="transformation.execution.started",
            target_type="transformation_execution",
            target_id=execution.pk,
            metadata={"status": execution.state},
        )
        return execution, lease_token, "claimed"


def _requester_membership_is_current(*, execution):
    """Return whether the requester still has an active execution role."""
    if not execution.requested_by.is_active:
        return False
    return Membership.objects.filter(
        organization_id=execution.proposal.organization_id,
        user_id=execution.requested_by_id,
        is_active=True,
        role__in=EXECUTION_ROLES,
    ).exists()


def _proposal_scope_is_exact(*, proposal):
    """Fail closed if a proposal no longer describes the exact execution scope."""
    return (
        proposal.organization_id == proposal.dataset.organization_id
        and proposal.source_version.dataset_id == proposal.dataset_id
        and proposal.source_artifact.dataset_version_id == proposal.source_version_id
        and proposal.operation == TransformationProposal.Operation.DROP_EXACT_DUPLICATE_ROWS
    )


def _mark_execution_failed(execution, code, *, policy_decision=None):
    """Fail a locked, running execution and its pending verification.

    The caller must hold the execution row lock and a matching lease.  Keeping
    this in one helper makes the pre-processing and final authorization checks
    produce identical lifecycle and audit evidence.
    """
    execution.state = TransformationExecution.State.FAILED
    execution.error_code = code
    if policy_decision is not None:
        execution.execution_policy_decision = policy_decision
    execution.finished_at = timezone.now()
    execution.lease_token = None
    execution.lease_expires_at = None
    update_fields = [
        "state", "error_code", "finished_at", "lease_token", "lease_expires_at",
    ]
    if policy_decision is not None:
        update_fields.append("execution_policy_decision")
    execution.save(update_fields=update_fields)
    record_event(
        organization=execution.proposal.organization,
        actor=execution.requested_by,
        event_type="transformation.execution.failed",
        target_type="transformation_execution",
        target_id=execution.pk,
        metadata={"status": execution.state, "reason": execution.error_code},
    )
    verification = TransformationVerification.objects.select_for_update().filter(
        execution=execution
    ).first()
    if verification and verification.state in {
        TransformationVerification.State.PENDING,
        TransformationVerification.State.RUNNING,
    }:
        verification.state = TransformationVerification.State.FAILED
        verification.error_code = code
        verification.finished_at = timezone.now()
        verification.save(update_fields=["state", "error_code", "finished_at"])
    return execution.state


def _authorize_before_processing(*, execution_id, lease_token):
    """Revalidate membership, scope and policy before any source bytes are read.

    This check intentionally runs before preview/parsing and before a derived
    output object is prepared.  The final check inside the output-registration
    transaction remains authoritative and catches revocation during processing.
    """
    with transaction.atomic():
        execution = TransformationExecution.objects.select_for_update().select_related(
            "proposal__organization", "proposal__dataset", "proposal__source_version",
            "proposal__source_artifact", "requested_by",
        ).filter(pk=execution_id).first()
        if (
            execution is None
            or execution.state != TransformationExecution.State.RUNNING
            or execution.lease_token != lease_token
        ):
            return "fenced", None
        proposal = execution.proposal
        if not _proposal_scope_is_exact(proposal=proposal):
            return _mark_execution_failed(execution, "execution_scope_mismatch"), None
        if not _requester_membership_is_current(execution=execution):
            return _mark_execution_failed(execution, "actor_membership_revoked"), None
        decision = evaluate_access(
            actor=execution.requested_by,
            dataset=proposal.dataset,
            action=AccessGrant.Action.TRANSFORM,
            purpose=proposal.purpose,
            dataset_version=proposal.source_version,
        )
        if not decision.allowed:
            return _mark_execution_failed(
                execution, "policy_denied", policy_decision=decision,
            ), decision
        return "authorized", decision


def _stage_output_object(*, execution, output_bytes, checksum_sha256):
    storage_key = (
        f"transformations/{execution.proposal.organization_id}/executions/{execution.pk}/"
        f"attempt-{execution.attempt_count}-{uuid.uuid4().hex}.csv"
    )
    candidate = TransformationStorageObject.objects.create(
        execution=execution,
        organization=execution.proposal.organization,
        attempt=execution.attempt_count,
        storage_key=storage_key,
        checksum_sha256=checksum_sha256,
        byte_size=len(output_bytes),
    )
    try:
        if quarantine_storage.exists(storage_key):
            raise TransformationError("output_storage_key_collision")
        stored_key = quarantine_storage.save(storage_key, ContentFile(output_bytes))
        candidate.storage_key = stored_key
        candidate.state = TransformationStorageObject.State.STORED
        candidate.save(update_fields=["storage_key", "state", "updated_at"])
    except Exception:
        try:
            candidate.last_error = "storage_write_failed"
            candidate.save(update_fields=["last_error", "updated_at"])
        except Exception:
            logger.exception("Could not record transformation storage write failure for %s", candidate.pk)
        raise
    return candidate


def _verify_staged_output_object(*, candidate, expected_checksum, expected_size):
    try:
        with quarantine_storage.open(candidate.storage_key, "rb") as stored:
            content = stored.read(MAX_BYTES + 1)
    except Exception as exc:
        raise TransformationError("output_storage_unavailable") from exc
    if len(content) > MAX_BYTES:
        raise TransformationError("output_size_limit_exceeded")
    digest = _digest(content)
    if (
        len(content) != candidate.byte_size
        or digest != candidate.checksum_sha256
        or len(content) != expected_size
        or digest != expected_checksum
    ):
        raise TransformationError("output_storage_integrity_failed")
    return content


def reconcile_transformation_storage_objects(*, older_than=timedelta(hours=1), limit=100, now=None):
    """Remove only verified, unreferenced objects from terminal failed executions."""
    now = now or timezone.now()
    cutoff = now - older_than
    candidate_ids = list(
        TransformationStorageObject.objects.filter(
            state__in=[TransformationStorageObject.State.PREPARED, TransformationStorageObject.State.STORED],
            created_at__lte=cutoff,
        ).order_by("created_at").values_list("pk", flat=True)[:max(1, min(int(limit), 1000))]
    )
    result = {"reconciled": 0, "referenced": 0, "retained": 0, "errors": 0}
    for candidate_id in candidate_ids:
        try:
            with transaction.atomic():
                # Lock only the candidate row here. Joining nullable artifact
                # relations under SELECT FOR UPDATE makes PostgreSQL reject the
                # query because the nullable side of an outer join cannot be
                # locked. The execution row is locked separately immediately
                # below, before its lifecycle state is inspected.
                candidate = TransformationStorageObject.objects.select_for_update().get(
                    pk=candidate_id
                )
                if candidate.state not in {
                    TransformationStorageObject.State.PREPARED,
                    TransformationStorageObject.State.STORED,
                }:
                    continue
                execution = TransformationExecution.objects.select_for_update().get(pk=candidate.execution_id)
                if execution.state in {TransformationExecution.State.QUEUED, TransformationExecution.State.RUNNING}:
                    result["retained"] += 1
                    continue
                artifact = Artifact.objects.filter(file=candidate.storage_key).first()
                if artifact:
                    is_execution_output = (
                        execution.output_artifact_id == artifact.pk
                        and execution.output_version_id == artifact.dataset_version_id
                        and artifact.checksum_sha256 == candidate.checksum_sha256
                        and artifact.byte_size == candidate.byte_size
                        and artifact.file.name == candidate.storage_key
                    )
                    if is_execution_output:
                        candidate.artifact = artifact
                        candidate.state = TransformationStorageObject.State.REFERENCED
                        candidate.last_error = ""
                        candidate.save(update_fields=["artifact", "state", "last_error", "updated_at"])
                        result["referenced"] += 1
                    else:
                        candidate.last_error = "storage_key_referenced_elsewhere"
                        candidate.save(update_fields=["last_error", "updated_at"])
                        result["retained"] += 1
                    continue
                if execution.state == TransformationExecution.State.SUCCEEDED:
                    if (
                        not execution.output_artifact_id
                        or execution.output_artifact.file.name == candidate.storage_key
                    ):
                        candidate.last_error = "terminal_execution_reference_unverified"
                        candidate.save(update_fields=["last_error", "updated_at"])
                        result["retained"] += 1
                        continue
                elif execution.state != TransformationExecution.State.FAILED:
                    candidate.last_error = "terminal_execution_reference_unverified"
                    candidate.save(update_fields=["last_error", "updated_at"])
                    result["retained"] += 1
                    continue
                if quarantine_storage.exists(candidate.storage_key):
                    try:
                        with quarantine_storage.open(candidate.storage_key, "rb") as stored:
                            content = stored.read(MAX_BYTES + 1)
                    except Exception:
                        candidate.last_error = "storage_read_failed"
                        candidate.save(update_fields=["last_error", "updated_at"])
                        result["retained"] += 1
                        continue
                    if (
                        len(content) > MAX_BYTES
                        or len(content) != candidate.byte_size
                        or _digest(content) != candidate.checksum_sha256
                    ):
                        candidate.last_error = "storage_identity_mismatch"
                        candidate.save(update_fields=["last_error", "updated_at"])
                        result["retained"] += 1
                        continue
                    quarantine_storage.delete(candidate.storage_key)
                candidate.state = TransformationStorageObject.State.RECONCILED
                candidate.last_error = ""
                candidate.reconciled_at = now
                candidate.save(update_fields=["state", "last_error", "reconciled_at", "updated_at"])
                result["reconciled"] += 1
        except Exception:
            logger.exception("Could not reconcile transformation storage object %s", candidate_id)
            result["errors"] += 1
    return result


def _lineage_for_execution(*, execution, output_version):
    proposal = execution.proposal
    now = timezone.now()
    input_node, _ = LineageDatasetNode.objects.get_or_create(
        organization=proposal.organization,
        namespace="sdix.dataset.version",
        name=str(proposal.source_version_id),
        defaults={"mapped_dataset": proposal.dataset, "mapped_version": proposal.source_version},
    )
    output_node, _ = LineageDatasetNode.objects.get_or_create(
        organization=proposal.organization,
        namespace="sdix.dataset.version",
        name=str(output_version.pk),
        defaults={"mapped_dataset": proposal.dataset, "mapped_version": output_version},
    )
    for node, version in ((input_node, proposal.source_version), (output_node, output_version)):
        if node.mapped_dataset_id != proposal.dataset_id or node.mapped_version_id != version.pk:
            raise TransformationError("lineage_version_mapping_conflict")
    facets = {
        "operation": proposal.operation,
        "operation_sha256": proposal.operation_sha256,
        "source_version_id": str(proposal.source_version_id),
        "output_version_id": str(output_version.pk),
        "source_sha256": proposal.source_checksum_sha256,
        "output_sha256": output_version.checksum_sha256,
    }
    event_hash = _canonical_digest({"run_id": str(execution.pk), "event_type": "COMPLETE", "facets": facets})
    event = LineageEvent.objects.create(
        organization=proposal.organization,
        run_id=execution.pk,
        job_namespace="sdix.transformations",
        job_name=proposal.operation,
        event_type=LineageEvent.EventType.COMPLETE,
        event_time=now,
        producer="",
        schema_url="",
        facets_summary=facets,
        event_hash=event_hash,
        created_by=execution.requested_by,
    )
    LineageEventDataset.objects.create(event=event, node=input_node, direction=LineageEventDataset.Direction.INPUT, ordinal=0)
    LineageEventDataset.objects.create(event=event, node=output_node, direction=LineageEventDataset.Direction.OUTPUT, ordinal=0)
    record_event(
        organization=proposal.organization,
        actor=execution.requested_by,
        event_type="transformation.lineage.created",
        target_type="lineage_event",
        target_id=event.pk,
        metadata={"status": "completed", "operation": proposal.operation},
    )
    return event


def _fail_execution(execution_id, lease_token, code, *, policy_decision=None):
    with transaction.atomic():
        execution = TransformationExecution.objects.select_for_update().select_related(
            "proposal__organization", "proposal__dataset", "proposal__source_version",
            "proposal__source_artifact", "requested_by",
        ).filter(pk=execution_id).first()
        if execution is None or execution.state != TransformationExecution.State.RUNNING or execution.lease_token != lease_token:
            return "fenced"
        return _mark_execution_failed(
            execution, code, policy_decision=policy_decision,
        )


def execute_transformation(*, execution_id):
    execution, lease_token, outcome = _claim_execution(execution_id)
    if outcome != "claimed":
        return outcome
    proposal = execution.proposal
    try:
        # Authorization must succeed before source bytes are read, parsed or
        # copied into private output storage.  The final check below remains
        # authoritative for revocations that happen during processing.
        authorization, _ = _authorize_before_processing(
            execution_id=execution.pk,
            lease_token=lease_token,
        )
        if authorization != "authorized":
            return authorization

        result = preview_tabular_transformation(
            artifact=proposal.source_artifact,
            operation=proposal.operation,
            parameters=proposal.parameters,
            expected_checksum=proposal.source_checksum_sha256,
            expected_storage_key=proposal.source_storage_key,
        )
        if result["output_sha256"] != proposal.impact.get("output_sha256"):
            raise TransformationError("preview_execution_mismatch")
        storage_object = _stage_output_object(
            execution=execution,
            output_bytes=result["output_bytes"],
            checksum_sha256=result["output_sha256"],
        )
        with transaction.atomic():
            locked = TransformationExecution.objects.select_for_update().select_related(
                "proposal__organization", "proposal__dataset", "proposal__source_version",
                "proposal__source_artifact", "requested_by",
            ).get(pk=execution.pk)
            if locked.state != TransformationExecution.State.RUNNING or locked.lease_token != lease_token:
                return "fenced"
            if not _proposal_scope_is_exact(proposal=locked.proposal):
                storage_object.last_error = "execution_failed_before_registration"
                storage_object.save(update_fields=["last_error", "updated_at"])
                return _mark_execution_failed(locked, "execution_scope_mismatch")
            if not _requester_membership_is_current(execution=locked):
                storage_object.last_error = "execution_failed_before_registration"
                storage_object.save(update_fields=["last_error", "updated_at"])
                return _mark_execution_failed(locked, "actor_membership_revoked")
            if locked.proposal.source_version.checksum_sha256 != locked.proposal.source_checksum_sha256:
                raise TransformationError("source_version_changed")
            decision = evaluate_access(
                actor=locked.requested_by,
                dataset=locked.proposal.dataset,
                action=AccessGrant.Action.TRANSFORM,
                purpose=locked.proposal.purpose,
                dataset_version=locked.proposal.source_version,
            )
            if not decision.allowed:
                storage_object.last_error = "execution_failed_before_registration"
                storage_object.save(update_fields=["last_error", "updated_at"])
                return _mark_execution_failed(
                    locked, "policy_denied", policy_decision=decision,
                )

            # Re-read and re-hash under the execution transaction immediately
            # before output registration; only these verified bytes are used.
            final_result = preview_tabular_transformation(
                artifact=locked.proposal.source_artifact,
                operation=locked.proposal.operation,
                parameters=locked.proposal.parameters,
                expected_checksum=locked.proposal.source_checksum_sha256,
                expected_storage_key=locked.proposal.source_storage_key,
            )
            if final_result["output_sha256"] != locked.proposal.impact.get("output_sha256"):
                raise TransformationError("preview_execution_mismatch")
            _verify_staged_output_object(
                candidate=storage_object,
                expected_checksum=final_result["output_sha256"],
                expected_size=len(final_result["output_bytes"]),
            )

            dataset = Dataset.objects.select_for_update().get(pk=locked.proposal.dataset_id)
            latest = dataset.versions.aggregate(maximum=Max("version_number"))["maximum"] or 0
            version = DatasetVersion.objects.create(
                dataset=dataset,
                version_number=latest + 1,
                label=f"Transformation {latest + 1}",
                description=f"Output of {locked.proposal.operation}.",
                checksum_sha256=final_result["output_sha256"],
                byte_size=len(final_result["output_bytes"]),
                record_count=final_result["preview"]["row_count_after"],
                schema_snapshot={"format": "csv", "columns": final_result["preview"]["schema"]},
                provenance_declaration={
                    "kind": "deterministic_transformation",
                    "execution_id": str(locked.pk),
                    "transformation_execution_id": str(locked.pk),
                    "source_version_id": str(locked.proposal.source_version_id),
                    "operation": locked.proposal.operation,
                    "operation_sha256": locked.proposal.operation_sha256,
                    "transformer_version": TRANSFORMER_VERSION,
                },
                created_by=locked.requested_by,
            )
            artifact = Artifact(
                dataset_version=version,
                original_filename=f"transformation-{str(locked.pk)[:12]}.csv",
                detected_format="csv",
                checksum_sha256=final_result["output_sha256"],
                byte_size=len(final_result["output_bytes"]),
                state=Artifact.State.QUARANTINED,
                file=storage_object.storage_key,
            )
            artifact.save()
            ArtifactScanOutboxEvent.objects.create(artifact=artifact)
            storage_object.artifact = artifact
            storage_object.state = TransformationStorageObject.State.REFERENCED
            storage_object.last_error = ""
            storage_object.save(update_fields=["artifact", "state", "last_error", "updated_at"])
            record_event(
                organization=dataset.organization,
                actor=locked.requested_by,
                event_type="dataset.artifact.quarantined",
                target_type="artifact",
                target_id=artifact.pk,
                metadata={"status": artifact.state, "output_version_id": str(version.pk)},
            )
            _lineage_for_execution(execution=locked, output_version=version)
            locked.state = TransformationExecution.State.SUCCEEDED
            locked.execution_policy_decision = decision
            locked.output_version = version
            locked.output_artifact = artifact
            locked.finished_at = timezone.now()
            locked.lease_token = None
            locked.lease_expires_at = None
            locked.save(update_fields=[
                "state", "execution_policy_decision", "output_version", "output_artifact", "finished_at",
                "lease_token", "lease_expires_at",
            ])
            record_event(
                organization=dataset.organization,
                actor=locked.requested_by,
                event_type="transformation.execution.completed",
                target_type="transformation_execution",
                target_id=locked.pk,
                metadata={
                    "status": locked.state,
                    "operation": locked.proposal.operation,
                    "output_version_id": str(version.pk),
                    "rows_removed": final_result["preview"]["duplicate_rows_removed"],
                },
            )
        return TransformationExecution.State.SUCCEEDED
    except Exception as exc:
        if isinstance(exc, TransformationError):
            code = exc.code
        elif isinstance(exc, ValidationError):
            code = "output_validation_failed"
        else:
            code = "transformation_internal_error"
            logger.exception("Transformation failed with an internal error for execution %s", execution_id)
        return _fail_execution(execution_id, lease_token, code)


@transaction.atomic
def complete_verification(*, execution, actor, request=None):
    # Lock only the execution row. The nullable output relations in
    # select_related() must not be included in PostgreSQL's FOR UPDATE
    # target list; otherwise verification fails with an outer-join error.
    locked = TransformationExecution.objects.select_for_update(of=("self",)).select_related(
        "proposal__organization", "proposal__source_version", "proposal__dataset",
        "output_version", "output_artifact", "requested_by",
    ).get(pk=execution.pk)
    if locked.state != TransformationExecution.State.SUCCEEDED or not locked.output_version_id:
        raise TransformationError("execution_not_succeeded")
    verification = TransformationVerification.objects.select_for_update().select_related(
        "before_readiness"
    ).get(execution=locked)
    if verification.state == TransformationVerification.State.COMPLETED:
        return verification
    verification.state = TransformationVerification.State.RUNNING
    verification.started_at = timezone.now()
    verification.error_code = ""
    verification.save(update_fields=["state", "started_at", "error_code"])
    output_artifact = Artifact.objects.select_for_update().filter(
        pk=locked.output_artifact_id,
        dataset_version=locked.output_version,
    ).first()
    if output_artifact is None:
        raise TransformationError("output_artifact_version_mismatch")
    if output_artifact.state != Artifact.State.CLEAN or output_artifact.scan_details.get("result") != "clean":
        raise TransformationError("output_scan_not_clean")
    verified,status,_,_=verify_artifact_content(output_artifact,expected_version=locked.output_version)
    if not verified:
        raise TransformationError(f"output_artifact_{status}")
    storage_object=TransformationStorageObject.objects.filter(
        execution=locked,
        artifact=output_artifact,
        state=TransformationStorageObject.State.REFERENCED,
        storage_key=output_artifact.file.name,
        checksum_sha256=output_artifact.checksum_sha256,
        byte_size=output_artifact.byte_size,
    ).first()
    if storage_object is None:
        raise TransformationError("output_storage_identity_unverified")
    inspection = InspectionRun.objects.filter(
        dataset_version=locked.output_version,
        artifact=output_artifact,
        state=InspectionRun.State.COMPLETED,
    ).order_by("-created_at", "-id").first()
    if inspection is None:
        raise TransformationError("output_inspection_not_completed")
    if (
        inspection.artifact_storage_key != output_artifact.file.name
        or inspection.artifact_checksum_sha256 != output_artifact.checksum_sha256
        or inspection.artifact_byte_size != output_artifact.byte_size
        or inspection.verified_sha256 != output_artifact.checksum_sha256
        or inspection.verified_byte_size != output_artifact.byte_size
        or inspection.summary.get("verified_storage_key") != output_artifact.file.name
    ):
        raise TransformationError("output_inspection_provenance_mismatch")

    after = create_assessment_record(
        version=locked.output_version,
        actor=actor,
        subject=locked.requested_by,
        purpose=locked.proposal.purpose,
        declared_context={"transformation_execution_id": str(locked.pk), "stage": "after"},
        artifact=output_artifact,
        inspection_run=inspection,
    )
    from apps.passport.services import create_passport_snapshot
    passport = create_passport_snapshot(
        version=locked.output_version,
        actor=actor,
        request=request,
        artifact=output_artifact,
        inspection_run=inspection,
    )
    before_snapshot = verification.before_readiness.snapshot
    after_snapshot = after.snapshot
    comparison = {
        "source_version_id": str(locked.proposal.source_version_id),
        "output_version_id": str(locked.output_version_id),
        "records_before": locked.proposal.preview["row_count_before"],
        "records_after": locked.proposal.preview["row_count_after"],
        "duplicate_rows_before": locked.proposal.preview["duplicate_rows_removed"],
        "duplicate_rows_after": inspection.summary.get("duplicate_row_count", 0),
        "record_count_before": locked.proposal.preview["row_count_before"],
        "record_count_after": locked.proposal.preview["row_count_after"],
        "rows_removed": locked.proposal.preview["duplicate_rows_removed"],
        "finding_codes_before": sorted({item["code"] for item in before_snapshot.get("source_references", {}).get("findings", [])}),
        "finding_codes_after": sorted({item["code"] for item in inspection.findings.values("code").distinct()}),
        "readiness_before": verification.before_readiness.outcome,
        "readiness_after": after.outcome,
        "readiness_checks_changed": before_snapshot.get("checks", []) != after_snapshot.get("checks", []),
    }
    verification.state = TransformationVerification.State.COMPLETED
    verification.output_inspection = inspection
    verification.after_readiness = after
    verification.passport = passport
    verification.comparison = comparison
    verification.finished_at = timezone.now()
    verification.save(update_fields=[
        "state", "output_inspection", "after_readiness", "passport", "comparison", "finished_at",
    ])
    record_event(
        organization=locked.proposal.organization,
        actor=actor,
        event_type="transformation.verified",
        target_type="transformation_verification",
        target_id=verification.pk,
        request=request,
        metadata={
            "status": verification.state,
            "output_version_id": str(locked.output_version_id),
            "source_version_id": str(locked.proposal.source_version_id),
        },
    )
    return verification
