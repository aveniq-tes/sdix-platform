import secrets
from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import NotFound, ValidationError

from .models import ResearchExecution
from .attempt_models import ExecutionAttempt, ExecutionEvent

MAX_ATTEMPTS = 3
MAX_OUTPUT_ITEMS = 100
MAX_MANIFEST_BYTES = 65536


def _validate_output_manifest(manifest):
    import json
    if not isinstance(manifest, dict):
        raise ValidationError({"output_manifest": "Must be a JSON object."})
    artifacts = manifest.get("artifacts", [])
    if not isinstance(artifacts, list) or len(artifacts) > MAX_OUTPUT_ITEMS:
        raise ValidationError({"output_manifest.artifacts": "Must be a list of at most 100 artifacts."})
    try:
        encoded = json.dumps(manifest, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    except (TypeError, ValueError):
        raise ValidationError({"output_manifest": "Must contain valid JSON values."})
    if len(encoded) > MAX_MANIFEST_BYTES:
        raise ValidationError({"output_manifest": "Manifest is too large."})
    if set(manifest) - {"artifacts", "summary"}:
        raise ValidationError({"output_manifest": "Unsupported manifest fields."})
    for item in artifacts:
        if not isinstance(item, dict) or set(item) - {"name", "media_type", "size_bytes", "sha256", "storage_key"}:
            raise ValidationError({"output_manifest.artifacts": "Artifact records contain unsupported fields."})
        if not isinstance(item.get("name"), str) or not item["name"] or len(item["name"]) > 255:
            raise ValidationError({"output_manifest.artifacts": "Artifact name is required and limited to 255 characters."})
        if not isinstance(item.get("size_bytes"), int) or isinstance(item["size_bytes"], bool) or item["size_bytes"] < 0:
            raise ValidationError({"output_manifest.artifacts": "Artifact size must be a non-negative integer."})
        digest = item.get("sha256", "")
        if not isinstance(digest, str) or len(digest) != 64 or any(ch not in "0123456789abcdef" for ch in digest.lower()):
            raise ValidationError({"output_manifest.artifacts": "Artifact checksum must be SHA-256."})
        key = item.get("storage_key", "")
        if not isinstance(key, str) or len(key) > 512 or key.startswith("/") or ".." in key.split("/"):
            raise ValidationError({"output_manifest.artifacts": "Storage key must be a safe relative key."})
    return manifest


def _verify_executor(attempt, credential, lease_token):
    if attempt.executor_identity != credential.prefix:
        raise ValidationError("Attempt is assigned to another executor.")
    digest = ExecutionAttempt.hash_lease_token(lease_token or "")
    if not attempt.lease_token_sha256 or not secrets.compare_digest(attempt.lease_token_sha256, digest):
        raise ValidationError("Invalid lease token.")
    if not attempt.lease_expires_at or attempt.lease_expires_at <= timezone.now():
        raise ValidationError("Lease has expired.")


def _event(execution, attempt, event_type, credential=None, metadata=None):
    ExecutionEvent.objects.create(
        execution=execution, attempt=attempt, event_type=event_type,
        actor_type="executor" if credential else "system",
        actor_identity=credential.prefix if credential else "lease-recovery",
        metadata=metadata or {},
    )


@transaction.atomic
def start_attempt(credential, attempt_id, lease_token):
    try:
        attempt = ExecutionAttempt.objects.select_for_update().select_related("execution").get(pk=attempt_id)
    except ExecutionAttempt.DoesNotExist:
        raise NotFound("Execution attempt not found.")
    _verify_executor(attempt, credential, lease_token)
    if attempt.state == ExecutionAttempt.State.RUNNING:
        return attempt
    if attempt.state != ExecutionAttempt.State.CLAIMED:
        raise ValidationError("Only claimed attempts may start.")
    execution = ResearchExecution.objects.select_for_update().get(pk=attempt.execution_id)
    if execution.state == ResearchExecution.State.CANCELLING:
        raise ValidationError("Cancellation has been requested; executor must acknowledge cancellation.")
    if execution.state != ResearchExecution.State.QUEUED:
        raise ValidationError("Execution is not in a startable state.")
    now = timezone.now()
    attempt.state = ExecutionAttempt.State.RUNNING
    attempt.started_at = now
    attempt.save(update_fields=["state", "started_at"])
    execution.state = ResearchExecution.State.RUNNING
    execution.started_at = now
    execution.save(update_fields=["state", "started_at"])
    _event(execution, attempt, "execution.started", credential)
    return attempt


@transaction.atomic
def finish_attempt(credential, attempt_id, lease_token, outcome, output_manifest=None, error_code=""):
    try:
        attempt = ExecutionAttempt.objects.select_for_update().select_related("execution").get(pk=attempt_id)
    except ExecutionAttempt.DoesNotExist:
        raise NotFound("Execution attempt not found.")
    _verify_executor(attempt, credential, lease_token)
    if outcome not in {"succeeded", "failed"}:
        raise ValidationError("Outcome must be succeeded or failed.")
    if outcome == "succeeded":
        manifest = _validate_output_manifest(output_manifest or {})
        error_code = ""
    else:
        manifest = {}
        if not error_code or len(error_code) > 80 or not error_code.replace("_", "").isalnum():
            raise ValidationError({"error_code": "Provide a short controlled error code."})
    terminal = ExecutionAttempt.State.SUCCEEDED if outcome == "succeeded" else ExecutionAttempt.State.FAILED
    if attempt.state == terminal:
        if (outcome == "succeeded" and attempt.output_manifest == manifest) or (outcome == "failed" and attempt.error_code == error_code):
            return attempt
        raise ValidationError("Attempt already finalized with a different result.")
    if attempt.state != ExecutionAttempt.State.RUNNING:
        raise ValidationError("Attempt must be running before it can be finalized.")
    execution = ResearchExecution.objects.select_for_update().get(pk=attempt.execution_id)
    if execution.state == ResearchExecution.State.CANCELLING:
        raise ValidationError("Cancellation is pending; acknowledge cancellation instead of finalizing.")
    now = timezone.now()
    attempt.state = terminal
    attempt.finished_at = now
    attempt.output_manifest = manifest
    attempt.error_code = error_code
    attempt.save(update_fields=["state", "finished_at", "output_manifest", "error_code"])
    execution.state = ResearchExecution.State.SUCCEEDED if outcome == "succeeded" else ResearchExecution.State.FAILED
    execution.finished_at = now
    execution.output_manifest = manifest
    execution.error_code = error_code
    if outcome == "succeeded" and not execution.started_at:
        execution.started_at = now
    execution.save(update_fields=["state", "finished_at", "output_manifest", "error_code", "started_at"])
    _event(execution, attempt, f"execution.{outcome}", credential, {"error_code": error_code} if error_code else {})
    return attempt


@transaction.atomic
def request_cancel(execution_id, actor):
    # Match the executor/recovery lock order: attempt first, then execution.
    candidate = ExecutionAttempt.objects.filter(
        execution_id=execution_id,
        state__in=[ExecutionAttempt.State.QUEUED, ExecutionAttempt.State.CLAIMED, ExecutionAttempt.State.RUNNING],
    ).order_by("-attempt_number").first()
    active = None
    if candidate is not None:
        active = ExecutionAttempt.objects.select_for_update().get(pk=candidate.pk)
    execution = ResearchExecution.objects.select_for_update().get(pk=execution_id)
    if execution.state in {ResearchExecution.State.SUCCEEDED, ResearchExecution.State.FAILED, ResearchExecution.State.CANCELLED}:
        raise ValidationError("Terminal executions cannot be cancelled.")
    if active and active.state == ExecutionAttempt.State.QUEUED:
        active.state = ExecutionAttempt.State.CANCELLED
        active.finished_at = timezone.now()
        active.save(update_fields=["state", "finished_at"])
        execution.state = ResearchExecution.State.CANCELLED
        execution.finished_at = active.finished_at
    elif active and active.state in {ExecutionAttempt.State.CLAIMED, ExecutionAttempt.State.RUNNING}:
        execution.state = ResearchExecution.State.CANCELLING
    else:
        execution.state = ResearchExecution.State.CANCELLED
        execution.finished_at = timezone.now()
    execution.save(update_fields=["state", "finished_at"])
    ExecutionEvent.objects.create(
        execution=execution, attempt=active, event_type="execution.cancel_requested",
        actor_type="user", actor_identity=str(actor.pk), metadata={},
    )
    return execution


@transaction.atomic
def acknowledge_cancel(credential, attempt_id, lease_token):
    try:
        attempt = ExecutionAttempt.objects.select_for_update().select_related("execution").get(pk=attempt_id)
    except ExecutionAttempt.DoesNotExist:
        raise NotFound("Execution attempt not found.")
    _verify_executor(attempt, credential, lease_token)
    execution = ResearchExecution.objects.select_for_update().get(pk=attempt.execution_id)
    if execution.state != ResearchExecution.State.CANCELLING:
        raise ValidationError("Execution has no pending cancellation request.")
    if attempt.state not in {ExecutionAttempt.State.CLAIMED, ExecutionAttempt.State.RUNNING}:
        raise ValidationError("Attempt cannot acknowledge cancellation.")
    now = timezone.now()
    attempt.state = ExecutionAttempt.State.CANCELLED
    attempt.finished_at = now
    attempt.save(update_fields=["state", "finished_at"])
    execution.state = ResearchExecution.State.CANCELLED
    execution.finished_at = now
    execution.save(update_fields=["state", "finished_at"])
    _event(execution, attempt, "execution.cancelled", credential)
    return attempt


@transaction.atomic
def recover_expired_attempts(now=None, max_attempts=MAX_ATTEMPTS):
    now = now or timezone.now()
    expired = list(ExecutionAttempt.objects.filter(
        state__in=[ExecutionAttempt.State.CLAIMED, ExecutionAttempt.State.RUNNING],
        lease_expires_at__lte=now,
    ).order_by("lease_expires_at").select_for_update()[:100])
    recovered = []
    for old in expired:
        execution = ResearchExecution.objects.select_for_update().get(pk=old.execution_id)
        old.state = ExecutionAttempt.State.LEASE_EXPIRED
        old.finished_at = now
        old.save(update_fields=["state", "finished_at"])
        _event(execution, old, "execution.lease_expired", metadata={"attempt_number": old.attempt_number})
        if execution.state == ResearchExecution.State.CANCELLING:
            execution.state = ResearchExecution.State.CANCELLED
            execution.finished_at = now
            execution.save(update_fields=["state", "finished_at"])
            recovered.append((old.pk, None))
        elif execution.state in {ResearchExecution.State.QUEUED, ResearchExecution.State.RUNNING} and old.attempt_number < max_attempts:
            new = ExecutionAttempt.objects.create(
                execution=execution, attempt_number=old.attempt_number + 1,
                snapshot_sha256=execution.snapshot_sha256,
                environment_sha256=execution.environment_sha256,
            )
            execution.state = ResearchExecution.State.QUEUED
            execution.started_at = None
            execution.save(update_fields=["state", "started_at"])
            _event(execution, new, "execution.retry_queued", metadata={"attempt_number": new.attempt_number})
            recovered.append((old.pk, new.pk))
        elif execution.state not in {ResearchExecution.State.CANCELLED, ResearchExecution.State.SUCCEEDED, ResearchExecution.State.FAILED}:
            execution.state = ResearchExecution.State.FAILED
            execution.error_code = "lease_expired_max_attempts"
            execution.finished_at = now
            execution.save(update_fields=["state", "error_code", "finished_at"])
            recovered.append((old.pk, None))
    return recovered
