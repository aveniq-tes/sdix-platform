from django.db import transaction
from rest_framework import generics, permissions
from rest_framework.exceptions import NotFound, PermissionDenied

from apps.audit.services import record_event
from apps.authn.models import APIKey
from apps.authn.permissions import APIKeyScopePermission
from apps.organizations.models import Membership
from apps.projects.models import ProjectDataset, ResearchProject

from .models import ResearchActivity
from .serializers import ResearchActivitySerializer


def _project_and_membership(request, project_id):
    queryset = ResearchProject.objects.filter(
        pk=project_id,
        organization__memberships__user=request.user,
        organization__memberships__is_active=True,
    ).select_related("organization")
    if isinstance(request.auth, APIKey):
        queryset = queryset.filter(organization_id=request.auth.organization_id)
    project = queryset.first()
    if project is None:
        raise NotFound("Research project not found.")
    membership = Membership.objects.filter(
        organization=project.organization,
        user=request.user,
        is_active=True,
    ).first()
    return project, membership


class ResearchActivityListCreateView(generics.ListCreateAPIView):
    serializer_class = ResearchActivitySerializer
    permission_classes = [permissions.IsAuthenticated, APIKeyScopePermission]
    required_scopes = {"GET": ["projects.read"], "POST": ["projects.write"]}

    def get_project_and_membership(self):
        return _project_and_membership(self.request, self.kwargs["project_id"])

    def get_queryset(self):
        project, _ = self.get_project_and_membership()
        queryset = ResearchActivity.objects.filter(project=project).select_related(
            "recorded_by", "dataset_version", "inspection_run", "supersedes"
        )
        activity_type = self.request.query_params.get("type")
        if activity_type:
            queryset = queryset.filter(activity_type=activity_type)
        return queryset

    def get_serializer_context(self):
        context = super().get_serializer_context()
        project, _ = self.get_project_and_membership()
        context["project"] = project
        return context

    @transaction.atomic
    def perform_create(self, serializer):
        project, membership = self.get_project_and_membership()
        if membership is None or membership.role == Membership.Role.AUDITOR:
            raise PermissionDenied("Read-only membership.")

        dataset_version_id = serializer.validated_data.get("dataset_version_id")
        inspection_run_id = serializer.validated_data.get("inspection_run_id")
        supersedes_id = serializer.validated_data.get("supersedes_id")

        if dataset_version_id and not ProjectDataset.objects.filter(
            project=project,
            dataset_version_id=dataset_version_id,
        ).exists():
            raise NotFound("Dataset version is not linked to this research project.")

        if inspection_run_id:
            from apps.inspection.models import InspectionRun

            run = InspectionRun.objects.filter(
                pk=inspection_run_id,
                organization=project.organization,
                state=InspectionRun.State.COMPLETED,
            ).first()
            if run is None:
                raise NotFound("Completed inspection run not found in this organisation.")
            if not dataset_version_id or run.dataset_version_id != dataset_version_id:
                raise NotFound("Inspection run must match the linked dataset version.")

        if supersedes_id and not ResearchActivity.objects.filter(
            pk=supersedes_id,
            project=project,
            activity_type=serializer.validated_data["activity_type"],
        ).exists():
            raise NotFound("Original activity to correct was not found in this project.")

        activity = serializer.save()
        record_event(
            organization=project.organization,
            actor=self.request.user,
            event_type="research_activity.created",
            target_type="research_activity",
            target_id=activity.pk,
            request=self.request,
        )


class ResearchActivityDetailView(generics.RetrieveAPIView):
    serializer_class = ResearchActivitySerializer
    permission_classes = [permissions.IsAuthenticated, APIKeyScopePermission]
    required_scopes = {"GET": ["projects.read"]}

    def get_queryset(self):
        project, _ = _project_and_membership(self.request, self.kwargs["project_id"])
        return ResearchActivity.objects.filter(project=project).select_related(
            "recorded_by", "dataset_version", "inspection_run", "supersedes"
        )
