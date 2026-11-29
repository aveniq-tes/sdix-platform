from pathlib import Path

from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.http import FileResponse
from rest_framework import permissions
from rest_framework.exceptions import APIException, NotFound
from rest_framework.views import APIView

from executor_runtime.quarantine_integrity import QuarantineIntegrityError
from apps.audit.models import AuditEvent
from apps.authn.models import APIKey
from apps.authn.permissions import APIKeyScopePermission
from apps.intake.downloads import open_verified_artifact
from apps.intake.models import Artifact
from apps.organizations.models import Membership, Organization


class ArtifactIntegrityConflict(APIException):
    status_code = 409
    default_detail = "Artifact integrity verification failed; download blocked."
    default_code = "artifact_integrity_conflict"


class ApprovedArtifactDownloadView(APIView):
    """Stream only approved artifacts to active members of their owning org."""

    permission_classes = [permissions.IsAuthenticated, APIKeyScopePermission]
    required_scopes = {"GET": ["artifacts.read"]}

    def get(self, request, organization_id, artifact_id):
        organization = Organization.objects.filter(pk=organization_id).first()
        if organization is None:
            raise NotFound("Organization not found.")

        if isinstance(request.auth, APIKey) and request.auth.organization_id != organization.pk:
            raise NotFound("Artifact not found.")

        membership = Membership.objects.filter(
            organization=organization,
            user=request.user,
            is_active=True,
        ).first()
        if membership is None:
            raise NotFound("Artifact not found.")

        artifact = (
            Artifact.objects.filter(
                pk=artifact_id,
                dataset_version__dataset__organization=organization,
                state=Artifact.State.APPROVED,
                review_file__review__organization=organization,
                review_file__review__status="approved",
            )
            .select_related(
                "dataset_version__dataset",
                "review_file__review",
            )
            .first()
        )
        if artifact is None:
            raise NotFound("Approved artifact not found.")

        try:
            verified_file = open_verified_artifact(artifact)
        except (QuarantineIntegrityError, OSError, ValueError) as exc:
            AuditEvent.objects.create(
                organization=organization,
                actor=request.user,
                event_type="artifact.download_blocked_integrity",
                target_type="artifact",
                target_id=str(artifact.pk),
                metadata={
                    "review_id": str(artifact.review_file.review_id),
                    "manifest_sha256": artifact.review_file.review.manifest_sha256,
                },
            )
            raise ArtifactIntegrityConflict() from exc

        AuditEvent.objects.create(
            organization=organization,
            actor=request.user,
            event_type="artifact.downloaded",
            target_type="artifact",
            target_id=str(artifact.pk),
            metadata={
                "review_id": str(artifact.review_file.review_id),
                "manifest_sha256": artifact.review_file.review.manifest_sha256,
                "sha256": artifact.checksum_sha256,
                "byte_size": artifact.byte_size,
            },
        )

        filename = f"artifact-{artifact.pk}{Path(artifact.file.name).suffix.lower()}"
        response = FileResponse(
            verified_file,
            as_attachment=True,
            filename=filename,
            content_type="application/octet-stream",
        )
        response["X-Content-Type-Options"] = "nosniff"
        response["Cache-Control"] = "private, no-store, max-age=0"
        response["Pragma"] = "no-cache"
        response["Content-Length"] = str(artifact.byte_size)
        return response
