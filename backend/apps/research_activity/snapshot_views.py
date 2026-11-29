from django.db import transaction
from rest_framework import generics, permissions
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.response import Response
from apps.authn.models import APIKey
from apps.authn.permissions import APIKeyScopePermission
from apps.audit.services import record_event
from apps.organizations.models import Membership
from apps.projects.models import ResearchProject
from .models import ReproducibilitySnapshot
from .snapshot_service import create_reproducibility_snapshot


def project_access(request, project_id):
    qs = ResearchProject.objects.filter(
        pk=project_id, organization__memberships__user=request.user,
        organization__memberships__is_active=True,
    ).select_related("organization")
    if isinstance(request.auth, APIKey):
        qs = qs.filter(organization_id=request.auth.organization_id)
    project = qs.first()
    if not project:
        raise NotFound("Research project not found.")
    member = Membership.objects.filter(
        organization=project.organization, user=request.user, is_active=True
    ).first()
    return project, member


class ReproducibilitySnapshotListCreateView(generics.GenericAPIView):
    permission_classes = [permissions.IsAuthenticated, APIKeyScopePermission]
    required_scopes = {"GET": ["projects.read"], "POST": ["projects.write"]}

    def get(self, request, project_id):
        project, _ = project_access(request, project_id)
        rows = ReproducibilitySnapshot.objects.filter(project=project).select_related("created_by")
        return Response([{
            "id": str(row.pk), "sequence": row.sequence, "manifest_sha256": row.manifest_sha256,
            "created_by": row.created_by.username, "created_at": row.created_at,
            "counts": row.manifest.get("counts", {}),
        } for row in rows])

    @transaction.atomic
    def post(self, request, project_id):
        project, member = project_access(request, project_id)
        if not member or member.role == Membership.Role.AUDITOR:
            raise PermissionDenied("Read-only membership.")
        # Serialize snapshot numbering for this project under concurrent requests.\n        project = ResearchProject.objects.select_for_update().get(pk=project.pk)\n        snapshot = create_reproducibility_snapshot(project, request.user)
        record_event(
            organization=project.organization, actor=request.user,
            event_type="research_snapshot.created", target_type="research_snapshot",
            target_id=snapshot.pk, request=request,
            metadata={"sequence": snapshot.sequence, "manifest_sha256": snapshot.manifest_sha256},
        )
        return Response({
            "id": str(snapshot.pk), "sequence": snapshot.sequence,
            "manifest_sha256": snapshot.manifest_sha256,
            "created_at": snapshot.created_at, "manifest": snapshot.manifest,
        }, status=201)


class ReproducibilitySnapshotDetailView(generics.RetrieveAPIView):
    permission_classes = [permissions.IsAuthenticated, APIKeyScopePermission]
    required_scopes = {"GET": ["projects.read"]}
    lookup_url_kwarg = "snapshot_id"

    def get_queryset(self):
        project, _ = project_access(self.request, self.kwargs["project_id"])
        return ReproducibilitySnapshot.objects.filter(project=project)

    def retrieve(self, request, *args, **kwargs):
        row = self.get_object()
        return Response({
            "id": str(row.pk), "sequence": row.sequence,
            "manifest_sha256": row.manifest_sha256, "created_by": row.created_by.username,
            "created_at": row.created_at, "manifest": row.manifest,
        })
