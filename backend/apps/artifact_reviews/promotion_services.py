from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction

from apps.artifact_reviews.models import ArtifactPromotion, ArtifactPromotionEvent, ArtifactReview
from apps.audit.models import AuditEvent
from apps.datasets.models import Dataset
from apps.organizations.models import Membership
from apps.projects.models import ResearchProject


PROMOTION_ROLES = {Membership.Role.OWNER, Membership.Role.ADMIN}


def _validate_destination(*, organization, destination_type, destination_id):
    if destination_type == ArtifactPromotion.DestinationType.PROJECT:
        destination = ResearchProject.objects.filter(
            pk=destination_id, organization=organization
        ).first()
    elif destination_type == ArtifactPromotion.DestinationType.DATASET:
        destination = Dataset.objects.filter(
            pk=destination_id, organization=organization
        ).first()
    else:
        raise ValidationError("Unsupported promotion destination type.")

    if destination is None:
        # Do not reveal whether a destination exists in another tenant.
        raise ValidationError("Destination is unavailable.")

    # Do not accept destinations that are already closed to research changes.
    if destination_type == ArtifactPromotion.DestinationType.PROJECT:
        allowed_states = {ResearchProject.Status.PLANNING, ResearchProject.Status.ACTIVE}
    else:
        allowed_states = {Dataset.Status.DRAFT, Dataset.Status.ACTIVE}
    if destination.status not in allowed_states:
        raise ValidationError("Destination is unavailable.")
    return destination


def _require_promoter(*, organization, actor):
    membership = Membership.objects.filter(
        organization=organization, user=actor, is_active=True
    ).first()
    if membership is None or membership.role not in PROMOTION_ROLES:
        raise PermissionDenied("Active organization owner or administrator required.")


@transaction.atomic
def request_promotion(
    *, review_id, actor, destination_type, destination_id,
    idempotency_key, manifest_sha256, rationale="",
):
    """Create a durable promotion request; this does not copy or register data."""
    if not actor or not actor.is_authenticated:
        raise PermissionDenied("Authenticated actor required.")
    if not isinstance(idempotency_key, str) or not idempotency_key.strip() or len(idempotency_key) > 128:
        raise ValidationError("A nonblank idempotency key (max 128 characters) is required.")
    if idempotency_key != idempotency_key.strip():
        raise ValidationError("Idempotency key must be trimmed.")
    if not isinstance(rationale, str) or len(rationale) > 1000:
        raise ValidationError("Rationale must be text of at most 1000 characters.")

    review = ArtifactReview.objects.select_for_update().select_related("organization").filter(pk=review_id).first()
    if review is None:
        raise ValidationError("Approved review is unavailable.")
    _require_promoter(organization=review.organization, actor=actor)

    if review.status != ArtifactReview.Status.APPROVED:
        raise ValidationError("Only approved reviews may be promoted.")
    if not isinstance(manifest_sha256, str) or manifest_sha256 != review.manifest_sha256:
        raise ValidationError("Manifest digest does not match the approved review.")
    if not review.inspection_report.get("approval_allowed") is True:
        raise ValidationError("The review gate does not permit promotion.")

    files = list(review.files.select_related("artifact").order_by("relative_path"))
    if not files or any(file_record.artifact_id is None for file_record in files):
        raise ValidationError("Review must be fully bound to persisted intake artifacts.")
    if any(
        file_record.artifact.state != "approved"
        or file_record.artifact.checksum_sha256 != file_record.sha256
        or file_record.artifact.byte_size != file_record.size_bytes
        for file_record in files
    ):
        raise ValidationError("Approved artifact bindings are no longer valid.")

    _validate_destination(
        organization=review.organization,
        destination_type=destination_type,
        destination_id=destination_id,
    )

    existing = ArtifactPromotion.objects.filter(
        organization=review.organization, idempotency_key=idempotency_key
    ).first()
    if existing:
        tuple_matches = (
            existing.review_id == review.pk
            and existing.destination_type == destination_type
            and existing.destination_id == destination_id
            and existing.manifest_sha256 == manifest_sha256
        )
        if not tuple_matches:
            raise ValidationError("Idempotency key was already used for a different promotion request.")
        return existing, False

    try:
        with transaction.atomic():
            promotion = ArtifactPromotion.objects.create(
                organization=review.organization,
                review=review,
                requester=actor,
                destination_type=destination_type,
                destination_id=destination_id,
                idempotency_key=idempotency_key,
                manifest_sha256=review.manifest_sha256,
                status=ArtifactPromotion.Status.REQUESTED,
            )
    except IntegrityError:
        # A concurrent request may have won the unique-key race. Re-read and
        # return only if the full idempotency tuple matches.
        promotion = ArtifactPromotion.objects.filter(
            organization=review.organization, idempotency_key=idempotency_key
        ).first()
        if promotion is None:
            raise
        if (
            promotion.review_id != review.pk
            or promotion.destination_type != destination_type
            or promotion.destination_id != destination_id
            or promotion.manifest_sha256 != manifest_sha256
        ):
            raise ValidationError("Idempotency key was already used for a different promotion request.")
        return promotion, False

    ArtifactPromotionEvent.objects.create(
        promotion=promotion,
        actor=actor,
        event_type="requested",
        to_status=promotion.status,
        reason=rationale.strip(),
        manifest_sha256=promotion.manifest_sha256,
        metadata={"destination_type": destination_type},
    )
    AuditEvent.objects.create(
        organization=promotion.organization,
        actor=actor,
        event_type="artifact_promotion.requested",
        target_type="artifact_promotion",
        target_id=str(promotion.pk),
        metadata={
            "review_id": str(review.pk),
            "manifest_sha256": promotion.manifest_sha256,
            "destination_type": destination_type,
            "destination_id": str(destination_id),
        },
    )
    return promotion, True
