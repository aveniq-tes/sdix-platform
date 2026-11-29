from django.db import transaction
from django.utils import timezone
from rest_framework import permissions, status
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.audit.services import record_event
from apps.authn.models import APIKey
from apps.authn.permissions import APIKeyScopePermission
from apps.intake.models import Artifact, ArtifactScanOutboxEvent
from apps.organizations.models import Membership, Organization


OPERATOR_ROLES = {Membership.Role.OWNER, Membership.Role.ADMIN}


def _artifact_for_member(request, organization_id, artifact_id, *, operator=False):
    organization = Organization.objects.filter(pk=organization_id).first()
    if organization is None:
        raise NotFound("Artifact not found.")

    if isinstance(request.auth, APIKey) and request.auth.organization_id != organization.pk:
        raise NotFound("Artifact not found.")

    membership = Membership.objects.filter(
        organization=organization,
        user=request.user,
        is_active=True,
    ).first()
    if membership is None:
        raise NotFound("Artifact not found.")
    if operator and membership.role not in OPERATOR_ROLES:
        raise PermissionDenied("Only organization owners and administrators can retry scans.")

    artifact = (
        Artifact.objects.filter(
            pk=artifact_id,
            dataset_version__dataset__organization=organization,
        )
        .select_related("dataset_version__dataset")
        .first()
    )
    if artifact is None:
        raise NotFound("Artifact not found.")
    return organization, membership, artifact


class ArtifactScanStatusView(APIView):
    """Expose safe scan lifecycle metadata to active members of the owning org."""

    permission_classes = [permissions.IsAuthenticated, APIKeyScopePermission]
    required_scopes = {"GET": ["artifacts.read"]}

    def get(self, request, organization_id, artifact_id):
        _organization, _membership, artifact = _artifact_for_member(
            request, organization_id, artifact_id
        )
        return Response(
            {
                "artifact_id": str(artifact.pk),
                "state": artifact.state,
                "created_at": artifact.created_at,
                "updated_at": artifact.updated_at,
                "scanner_name": artifact.scanner_name or None,
                "scanner_version": artifact.scanner_version or None,
            }
        )


class ArtifactScanRetryView(APIView):
    """Requeue a failed scan through its existing durable outbox event."""

    permission_classes = [permissions.IsAuthenticated, APIKeyScopePermission]
    required_scopes = {"POST": ["artifacts.scan.retry"]}

    def post(self, request, organization_id, artifact_id):
        if request.data:
            raise ValidationError("This endpoint does not accept a request body.")

        organization, _membership, artifact = _artifact_for_member(
            request, organization_id, artifact_id, operator=True
        )

        with transaction.atomic():
            locked_artifact = (
                Artifact.objects.select_for_update()
                .filter(pk=artifact.pk, dataset_version__dataset__organization=organization)
                .first()
            )
            if locked_artifact is None:
                raise NotFound("Artifact not found.")
            if locked_artifact.state != Artifact.State.FAILED:
                raise ValidationError(
                    {"state": "Only artifacts with a failed scan can be retried."}
                )

            event = (
                ArtifactScanOutboxEvent.objects.select_for_update()
                .filter(artifact=locked_artifact)
                .first()
            )
            if event is None:
                raise ValidationError(
                    {"scan": "No durable scan request exists; manual intervention is required."}
                )

            if event.status != ArtifactScanOutboxEvent.Status.PENDING:
                event.status = ArtifactScanOutboxEvent.Status.PENDING
                event.attempts = 0
                event.next_attempt_at = timezone.now()
                event.published_at = None
                event.last_error = ""
                event.save(
                    update_fields=[
                        "status",
                        "attempts",
                        "next_attempt_at",
                        "published_at",
                        "last_error",
                    ]
                )
                record_event(
                    organization=organization,
                    actor=request.user,
                    event_type="artifact.scan.retry_requested",
                    target_type="artifact",
                    target_id=locked_artifact.pk,
                    request=request,
                    metadata={"status": "retry_queued"},
                )
                queued = True
            else:
                queued = False

        return Response(
            {
                "artifact_id": str(locked_artifact.pk),
                "state": locked_artifact.state,
                "scan_status": "retry_queued",
                "already_queued": not queued,
            },
            status=status.HTTP_200_OK,
        )
