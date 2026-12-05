from pathlib import Path
import re
import uuid

from django.conf import settings
from django.db import transaction
from django.db.models import Max
from django.utils import timezone
from rest_framework import permissions, status
from rest_framework.exceptions import APIException, NotFound, PermissionDenied
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.audit.services import record_event
from apps.authn.models import APIKey
from apps.authn.permissions import APIKeyScopePermission
from apps.datasets.models import Dataset, DatasetVersion
from apps.organizations.models import Membership

from .models import Artifact, ArtifactScanOutboxEvent, artifact_upload_to
from .scan_policy import UPLOAD_RESERVATION_LEASE
from .storage import quarantine_storage
from .validation import hash_upload, validate_upload


class UploadReservationConflict(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "The upload reservation is no longer active."
    default_code = "upload_reservation_conflict"


class DatasetUploadView(APIView):
    required_scopes = {"POST": ["uploads.create"]}
    permission_classes = [permissions.IsAuthenticated, APIKeyScopePermission]
    parser_classes = [MultiPartParser, FormParser]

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
        if member is None:
            raise NotFound("Dataset not found.")
        if member.role == Membership.Role.AUDITOR:
            raise PermissionDenied("Auditors cannot upload data.")

        upload = request.FILES.get("file")
        max_bytes = settings.SDIX_MAX_UPLOAD_BYTES
        detected = validate_upload(upload, max_bytes)
        checksum, size = hash_upload(upload, max_bytes, detected)

        safe_name = Path(upload.name).name
        safe_name = (
            re.sub(r"[^A-Za-z0-9._ -]", "_", safe_name).strip(" .")[:255]
            or "uploaded-file"
        )

        # Phase 1: commit a durable Artifact row and its storage key BEFORE any
        # object-storage write. The row itself is the reservation, so the
        # orphan reconciler will never mistake an in-flight upload for an orphan.
        upload_token = uuid.uuid4()
        with transaction.atomic():
            dataset = Dataset.objects.select_for_update().filter(pk=dataset.pk).first()
            if dataset is None:
                raise NotFound("Dataset not found.")

            member = (
                Membership.objects.select_for_update()
                .filter(
                    organization=dataset.organization,
                    user=request.user,
                    is_active=True,
                )
                .first()
            )
            if member is None:
                raise NotFound("Dataset not found.")
            if member.role == Membership.Role.AUDITOR:
                raise PermissionDenied("Auditors cannot upload data.")

            next_version = (
                dataset.versions.aggregate(maximum=Max("version_number"))["maximum"]
                or 0
            ) + 1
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
                state=Artifact.State.UPLOADING,
                upload_token=upload_token,
                upload_lease_expires_at=timezone.now() + UPLOAD_RESERVATION_LEASE,
            )
            reserved_key = artifact_upload_to(artifact, safe_name)
            artifact.file = reserved_key
            artifact.save()

            record_event(
                organization=dataset.organization,
                actor=request.user,
                event_type="dataset.artifact.upload_reserved",
                target_type="artifact",
                target_id=artifact.pk,
                request=request,
                metadata={
                    "version_number": version.version_number,
                    "status": Artifact.State.UPLOADING,
                    "reason": "private_storage_key_reserved",
                },
            )

            artifact_id = artifact.pk
            version_id = version.pk
            version_number = version.version_number

        # Phase 2: write the object outside the database transaction. A crash
        # here leaves a durable, expiring Artifact reservation for recovery.
        try:
            upload.seek(0)
            stored_key = quarantine_storage.save(
                reserved_key,
                upload,
                max_length=Artifact._meta.get_field("file").max_length,
            )
            if stored_key != reserved_key:
                try:
                    quarantine_storage.delete(stored_key)
                except Exception:
                    # The unreferenced alternate key is still protected by the
                    # orphan reconciler's grace period and safe-delete checks.
                    pass
                raise RuntimeError("Private storage did not preserve the reserved key.")
        except Exception:
            # Make the reservation immediately eligible for recovery. Do not
            # delete the object here: storage may have completed before raising.
            with transaction.atomic():
                reservation = (
                    Artifact.objects.select_for_update()
                    .filter(
                        pk=artifact_id,
                        state=Artifact.State.UPLOADING,
                        upload_token=upload_token,
                    )
                    .first()
                )
                if reservation is not None:
                    reservation.upload_lease_expires_at = timezone.now()
                    reservation.scan_details = {"error_type": "storage_write_failed"}
                    reservation.save(
                        update_fields=[
                            "upload_lease_expires_at",
                            "scan_details",
                            "updated_at",
                        ]
                    )
            raise

        # Phase 3: atomically move the reservation into quarantine and create
        # its scan event. The object already exists and the key never changes.
        with transaction.atomic():
            reservation = (
                Artifact.objects.select_for_update()
                .filter(
                    pk=artifact_id,
                    state=Artifact.State.UPLOADING,
                    upload_token=upload_token,
                    file=reserved_key,
                )
                .select_related("dataset_version__dataset")
                .first()
            )
            if reservation is None:
                current = Artifact.objects.filter(pk=artifact_id).first()
                if (
                    current is None
                    or current.state != Artifact.State.QUARANTINED
                    or current.file.name != reserved_key
                ):
                    raise UploadReservationConflict()
                artifact = current
            else:
                reservation.state = Artifact.State.QUARANTINED
                reservation.upload_token = None
                reservation.upload_lease_expires_at = None
                reservation.save(
                    update_fields=[
                        "state",
                        "upload_token",
                        "upload_lease_expires_at",
                        "updated_at",
                    ]
                )
                ArtifactScanOutboxEvent.objects.create(artifact=reservation)
                record_event(
                    organization=reservation.dataset_version.dataset.organization,
                    actor=request.user,
                    event_type="dataset.artifact.quarantined",
                    target_type="artifact",
                    target_id=reservation.pk,
                    request=request,
                    metadata={
                        "version_number": version_number,
                        "status": reservation.state,
                    },
                )
                artifact = reservation

        return Response(
            {
                "artifact_id": str(artifact_id),
                "dataset_version_id": str(version_id),
                "version_number": version_number,
                "filename": safe_name,
                "format": detected,
                "sha256": checksum,
                "size_bytes": size,
                "state": artifact.state,
                "message": (
                    "Stored in private quarantine and queued for malware scanning. "
                    "Human approval is still required."
                ),
            },
            status=status.HTTP_201_CREATED,
        )
