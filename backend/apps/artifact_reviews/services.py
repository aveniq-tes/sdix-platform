from pathlib import Path, PurePosixPath
import hashlib
import hmac
import json

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from apps.audit.models import AuditEvent
from apps.artifact_reviews.models import ArtifactReview, ArtifactReviewEvent, ArtifactReviewFile
from apps.intake.models import Artifact
from apps.organizations.models import Membership
from executor_runtime.quarantine_integrity import (
    QuarantineIntegrityError,
    verify_quarantine_directory,
)

REVIEWER_ROLES = {Membership.Role.OWNER, Membership.Role.ADMIN, Membership.Role.AUDITOR}


def _require_reviewer(review, actor):
    membership = Membership.objects.filter(
        organization=review.organization, user=actor, is_active=True
    ).first()
    if membership is None or membership.role not in REVIEWER_ROLES:
        raise PermissionDenied("Active owner, administrator, or auditor role required.")


def _validated_manifest_files(manifest):
    if not isinstance(manifest, dict):
        raise ValidationError("Manifest must be an object.")
    supplied_digest = manifest.get("manifest_sha256")
    if not isinstance(supplied_digest, str) or len(supplied_digest) != 64:
        raise ValidationError("Manifest SHA-256 digest is required.")
    unsigned_manifest = {key: value for key, value in manifest.items() if key != "manifest_sha256"}
    try:
        canonical = json.dumps(unsigned_manifest, sort_keys=True, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValidationError("Manifest must contain valid JSON values.") from exc
    calculated_digest = hashlib.sha256(canonical).hexdigest()
    if not hmac.compare_digest(supplied_digest.lower(), calculated_digest):
        raise ValidationError("Manifest digest does not match its contents.")
    files = manifest.get("files")
    if not isinstance(files, list) or not files or len(files) > 250:
        raise ValidationError("Manifest must contain between 1 and 250 files.")
    seen = set()
    total = 0
    validated = []
    for item in files:
        if not isinstance(item, dict):
            raise ValidationError("Each manifest file must be an object.")
        path, digest = item.get("path"), item.get("sha256")
        extension, size = item.get("extension"), item.get("size_bytes")
        if not isinstance(path, str) or not path or "\\" in path:
            raise ValidationError("Manifest contains an unsafe file path.")
        parsed = PurePosixPath(path)
        if parsed.is_absolute() or any(part in {"", ".", ".."} for part in path.split("/")):
            raise ValidationError("Manifest contains an unsafe file path.")
        if path in seen:
            raise ValidationError("Manifest contains duplicate file paths.")
        seen.add(path)
        if not isinstance(digest, str) or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest.lower()):
            raise ValidationError("Manifest contains an invalid file digest.")
        if not isinstance(extension, str) or len(extension) > 16 or extension != PurePosixPath(path).suffix.lower():
            raise ValidationError("Manifest extension must match the file path suffix.")
        if not isinstance(size, int) or isinstance(size, bool) or size < 1 or size > 64 * 1024 * 1024:
            raise ValidationError("Manifest contains an invalid file size.")
        total += size
        if total > 256 * 1024 * 1024:
            raise ValidationError("Manifest exceeds the aggregate file size limit.")
        validated.append({"path": path, "extension": extension, "size_bytes": size, "sha256": digest.lower()})
    if manifest.get("file_count", len(files)) != len(files):
        raise ValidationError("Manifest file count does not match its file records.")
    if manifest.get("total_size_bytes", total) != total:
        raise ValidationError("Manifest total size does not match its file records.")
    return validated


def _verify_artifact_binding(*, artifact, organization, file_record, require_clean=True):
    if not isinstance(artifact, Artifact):
        raise ValidationError("Each manifest file must be bound to a persisted intake artifact.")
    if artifact.dataset_version.dataset.organization_id != organization.pk:
        raise ValidationError("Artifact belongs to a different organization.")
    version = artifact.dataset_version
    if version.checksum_sha256.lower() != artifact.checksum_sha256.lower():
        raise ValidationError("Dataset version checksum does not match its intake artifact.")
    if version.byte_size != artifact.byte_size:
        raise ValidationError("Dataset version size does not match its intake artifact.")
    if artifact.checksum_sha256.lower() != file_record["sha256"]:
        raise ValidationError("Artifact checksum does not match the review manifest.")
    if artifact.byte_size != file_record["size_bytes"]:
        raise ValidationError("Artifact size does not match the review manifest.")
    if not artifact.file or not artifact.file.name:
        raise ValidationError("Artifact has no private stored file.")
    if require_clean and (
        artifact.state != Artifact.State.CLEAN
        or not artifact.scanner_name.strip()
        or not artifact.scanner_version.strip()
    ):
        raise ValidationError("Artifact must have a recorded clean scanner result before human review.")
    try:
        storage = artifact.file.storage
        storage_root = Path(storage.location)
        relative_name = artifact.file.name
        relative_parts = PurePosixPath(relative_name)
        if (relative_parts.is_absolute() or not relative_name
                or any(part in {"", ".", ".."} for part in relative_name.split("/"))
                or "\\" in relative_name):
            raise ValidationError("Artifact storage key is not a safe relative path.")
        stored_path = Path(storage.path(relative_name))
        expected_path = storage_root.joinpath(*relative_parts.parts)
        if stored_path != expected_path:
            raise ValidationError("Artifact storage path is not canonical.")
        if stored_path.suffix.lower() != file_record["extension"]:
            raise ValidationError("Stored artifact extension does not match the review manifest.")
        mini_manifest = {
            "manifest_version": 1,
            "status": "review_required",
            "files": [{
                "path": relative_name,
                "extension": stored_path.suffix.lower(),
                "size_bytes": file_record["size_bytes"],
                "sha256": file_record["sha256"],
            }],
            "file_count": 1,
            "total_size_bytes": file_record["size_bytes"],
            "source": "django_private_storage",
        }
        canonical = json.dumps(mini_manifest, sort_keys=True, separators=(",", ":")).encode("utf-8")
        mini_manifest["manifest_sha256"] = hashlib.sha256(canonical).hexdigest()
        verify_quarantine_directory(storage_root, mini_manifest)
    except (OSError, ValueError, NotImplementedError, QuarantineIntegrityError) as exc:
        raise ValidationError("Private artifact bytes could not be verified.") from exc
    return artifact


@transaction.atomic
def create_review(*, organization, actor, quarantine_reference, manifest, report, artifact_bindings=None):
    if not actor or not actor.is_authenticated:
        raise PermissionDenied("Authenticated actor required.")
    membership = Membership.objects.filter(
        organization=organization, user=actor, is_active=True
    ).first()
    if membership is None:
        raise PermissionDenied("Active organization membership required for intake.")
    digest = manifest.get("manifest_sha256") if isinstance(manifest, dict) else None
    if not isinstance(digest, str) or len(digest) != 64 or any(ch not in "0123456789abcdef" for ch in digest.lower()):
        raise ValidationError("Verified SHA-256 digest required.")
    if not isinstance(quarantine_reference, str) or not quarantine_reference.strip() or len(quarantine_reference) > 500:
        raise ValidationError("Opaque quarantine reference required.")
    if not isinstance(report, dict) or report.get("manifest_sha256") != digest.lower():
        raise ValidationError("Inspection report must be bound to the same manifest digest.")
    files = _validated_manifest_files(manifest)
    bindings = artifact_bindings if isinstance(artifact_bindings, dict) else {}
    if artifact_bindings is not None and not isinstance(artifact_bindings, dict):
        raise ValidationError("Artifact bindings must map manifest paths to intake artifacts.")
    if bindings and set(bindings) != {item["path"] for item in files}:
        raise ValidationError("Artifact bindings must cover every manifest file exactly once.")
    bound_artifacts = []
    if bindings:
        for item in files:
            artifact = Artifact.objects.select_for_update().select_related(
                "dataset_version__dataset"
            ).get(pk=getattr(bindings[item["path"]], "pk", bindings[item["path"]]))
            _verify_artifact_binding(artifact=artifact, organization=organization, file_record=item)
            bound_artifacts.append(artifact)
        if len({item.pk for item in bound_artifacts}) != len(bound_artifacts):
            raise ValidationError("An intake artifact cannot represent multiple manifest files.")
    gate_passed = report.get("approval_allowed") is True and report.get("status") == "eligible_for_human_review"
    pending = gate_passed and len(bound_artifacts) == len(files)
    review_status = ArtifactReview.Status.REVIEW_PENDING if pending else ArtifactReview.Status.BLOCKED
    review = ArtifactReview.objects.create(
        organization=organization, created_by=actor,
        quarantine_reference=quarantine_reference, manifest_sha256=digest.lower(),
        manifest_snapshot=manifest, inspection_report=report, status=review_status,
    )
    artifact_by_path = dict(zip((item["path"] for item in files), bound_artifacts))
    ArtifactReviewFile.objects.bulk_create([
        ArtifactReviewFile(
            review=review, artifact=artifact_by_path.get(item["path"]),
            relative_path=item["path"], extension=item["extension"],
            size_bytes=item["size_bytes"], sha256=item["sha256"],
        ) for item in files
    ])
    ArtifactReviewEvent.objects.create(
        review=review, actor=actor, event_type="intake", to_status=review_status,
        reason="Persisted from trusted inspection report and bound intake artifacts.",
        manifest_sha256=digest.lower(),
        metadata={"gate_status": report.get("status", "unknown"), "file_count": len(files),
                  "bound_artifact_count": len(bound_artifacts)},
    )
    AuditEvent.objects.create(
        organization=organization, actor=actor, event_type="artifact_review.created",
        target_type="artifact_review", target_id=str(review.id),
        metadata={"status": review_status, "manifest_sha256": digest, "file_count": len(files),
                  "bound_artifact_count": len(bound_artifacts)},
    )
    return review


@transaction.atomic
def decide_review(*, review_id, actor, decision, reason, manifest_sha256):
    if decision not in {"approve", "reject"}:
        raise ValidationError("Decision must be approve or reject.")
    if not isinstance(reason, str) or not reason.strip() or len(reason.strip()) > 4000:
        raise ValidationError("Decision reason required (max 4000 chars).")
    review = ArtifactReview.objects.select_for_update().select_related("organization").get(pk=review_id)
    _require_reviewer(review, actor)
    if review.status != ArtifactReview.Status.REVIEW_PENDING:
        raise ValidationError("Review is not pending; decision cannot be changed.")
    if manifest_sha256 != review.manifest_sha256:
        raise ValidationError("Digest mismatch: decision is not for this artifact version.")
    file_records = list(review.files.select_related("artifact__dataset_version__dataset").order_by("relative_path"))
    if not file_records or any(item.artifact_id is None for item in file_records):
        raise ValidationError("Review is not bound to all persisted intake artifacts.")
    artifacts = []
    for item in file_records:
        artifact = Artifact.objects.select_for_update().select_related(
            "dataset_version__dataset"
        ).get(pk=item.artifact_id)
        expected = {
            "path": item.relative_path,
            "extension": item.extension,
            "size_bytes": item.size_bytes,
            "sha256": item.sha256,
        }
        if decision == "approve":
            if review.inspection_report.get("approval_allowed") is not True:
                raise ValidationError("Gate prevents approval.")
            _verify_artifact_binding(artifact=artifact, organization=review.organization, file_record=expected)
        else:
            if artifact.dataset_version.dataset.organization_id != review.organization_id:
                raise ValidationError("Artifact organization no longer matches review organization.")
            if artifact.checksum_sha256.lower() != item.sha256 or artifact.byte_size != item.size_bytes:
                raise ValidationError("Artifact metadata no longer matches the review manifest.")
        artifacts.append((artifact, item))

    new_status = ArtifactReview.Status.APPROVED if decision == "approve" else ArtifactReview.Status.REJECTED
    updated = ArtifactReview.objects.filter(
        pk=review.pk, status=ArtifactReview.Status.REVIEW_PENDING
    ).update(status=new_status)
    if updated != 1:
        raise ValidationError("Review state changed concurrently; reload before deciding.")

    for artifact, item in artifacts:
        artifact.state = Artifact.State.APPROVED if decision == "approve" else Artifact.State.REJECTED
        artifact.save(update_fields=["state", "updated_at"])
        AuditEvent.objects.create(
            organization=review.organization, actor=actor,
            event_type=f"artifact.{decision}", target_type="artifact",
            target_id=str(artifact.pk),
            metadata={"review_id": str(review.pk), "manifest_sha256": review.manifest_sha256,
                      "relative_path": item.relative_path},
        )

    event = ArtifactReviewEvent.objects.create(
        review=review, actor=actor, event_type=decision, from_status=review.status,
        to_status=new_status, reason=reason.strip(), manifest_sha256=review.manifest_sha256,
        metadata={"artifact_count": len(artifacts), "artifact_ids": [str(a.pk) for a, _ in artifacts]},
    )
    AuditEvent.objects.create(
        organization=review.organization, actor=actor,
        event_type=f"artifact_review.{decision}", target_type="artifact_review",
        target_id=str(review.pk),
        metadata={"manifest_sha256": review.manifest_sha256, "reason": reason.strip(),
                  "artifact_count": len(artifacts)},
    )
    review.status = new_status
    return review, event
