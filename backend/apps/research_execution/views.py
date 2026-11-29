from django.db import transaction
from rest_framework import generics, permissions
from rest_framework.exceptions import NotFound, PermissionDenied

from apps.authn.models import APIKey
from apps.authn.permissions import APIKeyScopePermission
from apps.audit.services import record_event
from apps.organizations.models import Membership
from apps.projects.models import ResearchProject
from .models import ExecutionEnvironment, ResearchExecution
from .serializers import ExecutionEnvironmentSerializer, ResearchExecutionSerializer


def get_project_access(request, project_id):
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
        organization=project.organization, user=request.user, is_active=True,
    ).first()
    return project, membership


class ExecutionEnvironmentListCreateView(generics.ListCreateAPIView):
    serializer_class = ExecutionEnvironmentSerializer
    permission_classes = [permissions.IsAuthenticated, APIKeyScopePermission]
    required_scopes = {"GET": ["projects.read"], "POST": ["projects.write"]}

    def get_project(self):
        return get_project_access(self.request, self.kwargs["project_id"])[0]

    def get_queryset(self):
        project = self.get_project()
        return ExecutionEnvironment.objects.filter(organization=project.organization).select_related("created_by")

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["project"] = self.get_project()
        return context

    def perform_create(self, serializer):
        project, membership = get_project_access(self.request, self.kwargs["project_id"])
        if membership is None or membership.role == Membership.Role.AUDITOR:
            raise PermissionDenied("Read-only membership.")
        environment = serializer.save(organization=project.organization, created_by=self.request.user)
        record_event(
            organization=project.organization, actor=self.request.user,
            event_type="research_execution.environment_created",
            target_type="execution_environment", target_id=environment.pk,
            request=self.request,
        )


class ResearchExecutionListCreateView(generics.ListCreateAPIView):
    serializer_class = ResearchExecutionSerializer
    permission_classes = [permissions.IsAuthenticated, APIKeyScopePermission]
    required_scopes = {"GET": ["projects.read"], "POST": ["projects.write"]}

    def get_project_and_membership(self):
        return get_project_access(self.request, self.kwargs["project_id"])

    def get_queryset(self):
        project, _ = self.get_project_and_membership()
        return ResearchExecution.objects.filter(project=project).select_related(
            "snapshot", "environment", "requested_by",
        )

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["project"] = self.get_project_and_membership()[0]
        return context

    @transaction.atomic
    def perform_create(self, serializer):
        project, membership = self.get_project_and_membership()
        if membership is None or membership.role == Membership.Role.AUDITOR:
            raise PermissionDenied("Read-only membership.")
        execution = serializer.save()
        record_event(
            organization=project.organization, actor=self.request.user,
            event_type="research_execution.planned",
            target_type="research_execution", target_id=execution.pk,
            request=self.request,
            metadata={
                "snapshot_sha256": execution.snapshot_sha256,
                "environment_id": str(execution.environment_id),
            },
        )


class ResearchExecutionDetailView(generics.RetrieveAPIView):
    serializer_class = ResearchExecutionSerializer
    permission_classes = [permissions.IsAuthenticated, APIKeyScopePermission]
    required_scopes = {"GET": ["projects.read"]}

    def get_queryset(self):
        project, _ = get_project_access(self.request, self.kwargs["project_id"])
        return ResearchExecution.objects.filter(project=project).select_related(
            "snapshot", "environment", "requested_by",
        )
