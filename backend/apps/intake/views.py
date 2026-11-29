from apps.authn.permissions import APIKeyScopePermission
import re
from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.db.models import Max
from rest_framework import permissions, status
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.authn.models import APIKey
from apps.audit.services import record_event
from apps.datasets.models import Dataset, DatasetVersion
from apps.organizations.models import Membership

from .models import Artifact
from .validation import hash_upload, validate_upload


class DatasetUploadView(APIView):
    required_scopes = {"POST": ["uploads.create"]}
    permission_classes = [permissions.IsAuthenticated, APIKeyScopePermission]
    parser_classes = [MultiPartParser, FormParser]

    @transaction.atomic
    def post(self, request, dataset_id):
        dataset_queryset = Dataset.objects.filter(
            pk=dataset_id,
            organization__memberships__user=request.user,
            organization__memberships__is_active=True,
        )

        if isinstance(request.auth, APIKey):
            dataset_queryset = dataset_queryset.filter(
                organization_id=request.auth.organization_id
            )

        dataset = dataset_queryset.distinct().first()
        if dataset is None:
            raise NotFound("Dataset not found.")

        member = Membership.objects.filter(
            organization=dataset.organization,
            user=request.user,
            is_active=True,
        ).first()
        if member is not None and member.role == Membership.Role.AUDITOR:
            raise PermissionDenied("Auditors cannot upload data.")

        upload = request.FILES.get("file")
        max_bytes = settings.SDIX_MAX_UPLOAD_BYTES
        detected = validate_upload(upload, max_bytes)
        checksum, size = hash_upload(upload, max_bytes, detected)

        # Serialize version-number allocation in PostgreSQL by locking the parent dataset.
        dataset = Dataset.objects.select_for_update().get(pk=dataset.pk)
        next_version = (
            dataset.versions.aggregate(maximum=Max("version_number"))["maximum"] or 0
        ) + 1
        safe_name = Path(upload.name).name
        safe_name = (
            re.sub(r"[^A-Za-z0-9._ -]", "_", safe_name).strip(" .")[:255]
            or "uploaded-file"
        )
        suffix = Path(safe_name).suffix.lower()
        version = DatasetVersion.objects.create(
            dataset=dataset,
            version_number=next_version,
            label=f"Upload {next_version}",
            description="File received into private quarantine.",
            created_by=request.user,
            checksum_sha256=checksum,
            byte_size=size,
            provenance_declaration={"declared_filename": safe_name},
        )
        artifact = Artifact(
            dataset_version=version,
            original_filename=safe_name,
            detected_format=detected,
            checksum_sha256=checksum,
            byte_size=size,
            state=Artifact.State.QUARANTINED,
        )
        try:
            # artifact_upload_to ignores this basename and generates the key
            # from trusted organization/dataset/version/artifact identifiers.
            artifact.file.save(safe_name, upload, save=False)
            artifact.save()
            record_event(
                organization=dataset.organization,
                actor=request.user,
                event_type="dataset.artifact.quarantined",
                target_type="artifact",
                target_id=artifact.pk,
                request=request,
                metadata={
                    "version_number": version.version_number,
                    "status": artifact.state,
                },
            )
        except Exception:
            if artifact.file and artifact.file.name:
                artifact.file.storage.delete(artifact.file.name)
            raise

        return Response(
            {
                "artifact_id": str(artifact.pk),
                "dataset_version_id": str(version.pk),
                "version_number": version.version_number,
                "filename": safe_name,
                "format": detected,
                "sha256": checksum,
                "size_bytes": size,
                "state": artifact.state,
                "message": (
                    "Stored in private quarantine. No scan or approval "
                    "has been performed."
                ),
            },
            status=status.HTTP_201_CREATED,
        )
