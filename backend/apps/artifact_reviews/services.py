from pathlib import PurePosixPath
import hashlib
import hmac
import json

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from apps.audit.models import AuditEvent
from apps.artifact_reviews.models import ArtifactReview, ArtifactReviewEvent, ArtifactReviewFile
from apps.organizations.models import Membership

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
        canonical = json.dumps(
            unsigned_manifest, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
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
        path = item.get("path")
        digest = item.get("sha256")
        extension = item.get("extension")
        size = item.get("size_bytes")
        if not isinstance(path, str) or not path or "\\\\" in path:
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


@transaction.atomic
def create_review(*, organization, actor, quarantine_reference, manifest, report):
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
    pending = report.get("approval_allowed") is True and report.get("status") == "eligible_for_human_review"
    review_status = ArtifactReview.Status.REVIEW_PENDING if pending else ArtifactReview.Status.BLOCKED
    review = ArtifactReview.objects.create(
        organization=organization, created_by=actor,
        quarantine_reference=quarantine_reference, manifest_sha256=digest.lower(),
        manifest_snapshot=manifest, inspection_report=report, status=review_status,
    )
    ArtifactReviewFile.objects.bulk_create([
        ArtifactReviewFile(
            review=review, relative_path=item["path"], extension=item["extension"],
            size_bytes=item["size_bytes"], sha256=item["sha256"],
        ) for item in files
    ])
    ArtifactReviewEvent.objects.create(
        review=review, actor=actor, event_type="intake", to_status=review_status,
        reason="Persisted from trusted inspection report.", manifest_sha256=digest.lower(),
        metadata={"gate_status": report.get("status", "unknown"), "file_count": len(files)},
    )
    AuditEvent.objects.create(
        organization=organization, actor=actor, event_type="artifact_review.created",
        target_type="artifact_review", target_id=str(review.id),
        metadata={"status": review_status, "manifest_sha256": digest, "file_count": len(files)},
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
    if decision == "approve" and review.inspection_report.get("approval_allowed") is not True:
        raise ValidationError("Gate prevents approval.")
    new_status = ArtifactReview.Status.APPROVED if decision == "approve" else ArtifactReview.Status.REJECTED
    updated = ArtifactReview.objects.filter(
        pk=review.pk, status=ArtifactReview.Status.REVIEW_PENDING
    ).update(status=new_status)
    if updated != 1:
        raise ValidationError("Review state changed concurrently; reload before deciding.")
    event = ArtifactReviewEvent.objects.create(
        review=review, actor=actor, event_type=decision, from_status=review.status,
        to_status=new_status, reason=reason.strip(), manifest_sha256=review.manifest_sha256,
    )
    AuditEvent.objects.create(
        organization=review.organization, actor=actor,
        event_type=f"artifact_review.{decision}", target_type="artifact_review",
        target_id=str(review.id),
        metadata={"manifest_sha256": review.manifest_sha256, "reason": reason.strip()},
    )
    review.status = new_status
    return review, event
