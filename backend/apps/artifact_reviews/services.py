from django.core.exceptions import PermissionDenied,ValidationError
from django.db import transaction
from apps.audit.models import AuditEvent
from apps.artifact_reviews.models import ArtifactReview,ArtifactReviewEvent
from apps.organizations.models import Membership
REVIEWER_ROLES={Membership.Role.OWNER,Membership.Role.ADMIN,Membership.Role.AUDITOR}
def _require_reviewer(review,actor):
    membership=Membership.objects.filter(organization=review.organization,user=actor,is_active=True).first()
    if membership is None or membership.role not in REVIEWER_ROLES: raise PermissionDenied("Active owner, administrator, or auditor role required.")
@transaction.atomic
def create_review(*,organization,actor,quarantine_reference,manifest,report):
    if not actor or not actor.is_authenticated: raise PermissionDenied("Authenticated actor required.")
    membership=Membership.objects.filter(organization=organization,user=actor,is_active=True).first()
    if membership is None: raise PermissionDenied("Active organization membership required for intake.")
    digest=manifest.get("manifest_sha256") if isinstance(manifest,dict) else None
    if not isinstance(digest,str) or len(digest)!=64 or any(ch not in "0123456789abcdef" for ch in digest.lower()): raise ValidationError("Verified SHA-256 digest required.")
    if not isinstance(quarantine_reference,str) or not quarantine_reference.strip() or len(quarantine_reference)>500: raise ValidationError("Opaque quarantine reference required.")
    if not isinstance(report,dict) or report.get("manifest_sha256")!=digest: raise ValidationError("Inspection report must be bound to the same manifest digest.")
    pending=report.get("approval_allowed") is True and report.get("status")=="eligible_for_human_review"
    status=ArtifactReview.Status.REVIEW_PENDING if pending else ArtifactReview.Status.BLOCKED
    review=ArtifactReview.objects.create(organization=organization,created_by=actor,quarantine_reference=quarantine_reference,manifest_sha256=digest,manifest_snapshot=manifest,inspection_report=report,status=status)
    ArtifactReviewEvent.objects.create(review=review,actor=actor,event_type="intake",to_status=status,reason="Persisted from trusted inspection report.",manifest_sha256=digest,metadata={"gate_status":report.get("status","unknown")})
    AuditEvent.objects.create(organization=organization,actor=actor,event_type="artifact_review.created",target_type="artifact_review",target_id=str(review.id),metadata={"status":status,"manifest_sha256":digest})
    return review
@transaction.atomic
def decide_review(*,review_id,actor,decision,reason,manifest_sha256):
    if decision not in {"approve","reject"}: raise ValidationError("Decision must be approve or reject.")
    if not isinstance(reason,str) or not reason.strip() or len(reason.strip())>4000: raise ValidationError("Decision reason required (max 4000 chars).")
    review=ArtifactReview.objects.select_for_update().select_related("organization").get(pk=review_id)
    _require_reviewer(review,actor)
    if review.status!=ArtifactReview.Status.REVIEW_PENDING: raise ValidationError("Review is not pending; decision cannot be changed.")
    if manifest_sha256!=review.manifest_sha256: raise ValidationError("Digest mismatch: decision is not for this artifact version.")
    if decision=="approve" and review.inspection_report.get("approval_allowed") is not True: raise ValidationError("Gate prevents approval.")
    status=ArtifactReview.Status.APPROVED if decision=="approve" else ArtifactReview.Status.REJECTED
    ArtifactReview.objects.filter(pk=review.pk,status=ArtifactReview.Status.REVIEW_PENDING).update(status=status)
    event=ArtifactReviewEvent.objects.create(review=review,actor=actor,event_type=decision,from_status=review.status,to_status=status,reason=reason.strip(),manifest_sha256=review.manifest_sha256)
    AuditEvent.objects.create(organization=review.organization,actor=actor,event_type=f"artifact_review.{decision}",target_type="artifact_review",target_id=str(review.id),metadata={"manifest_sha256":review.manifest_sha256,"reason":reason.strip()})
    review.status=status
    return review,event
