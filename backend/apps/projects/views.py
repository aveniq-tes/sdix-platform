from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.db.models import Count
from rest_framework import generics, permissions
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError

from apps.audit.services import record_event
from apps.authn.models import APIKey
from apps.authn.permissions import APIKeyScopePermission
from apps.datasets.models import DatasetVersion
from apps.organizations.models import Membership, Organization

from .models import ProjectDataset, ResearchProject
from .serializers import ProjectDatasetSerializer, ResearchProjectSerializer


def _organization_for_request(request, organization_id):
    organization = Organization.objects.filter(pk=organization_id).first()
    if organization is None:
        raise NotFound("Organisation not found.")

    if isinstance(request.auth, APIKey) and request.auth.organization_id != organization.pk:
        raise NotFound("Organisation not found.")

    membership = Membership.objects.filter(
        organization=organization,
        user=request.user,
        is_active=True,
    ).first()
    if membership is None:
        raise NotFound("Organisation not found.")
    return organization, membership


def _project_queryset(request):
    queryset = ResearchProject.objects.filter(
        organization__memberships__user=request.user,
        organization__memberships__is_active=True,
    ).annotate(dataset_count=Count("dataset_links", distinct=True)).distinct()

    if isinstance(request.auth, APIKey):
        queryset = queryset.filter(organization_id=request.auth.organization_id)
    return queryset


class OrganizationProjectListCreateView(generics.ListCreateAPIView):
    serializer_class = ResearchProjectSerializer
    permission_classes = [permissions.IsAuthenticated, APIKeyScopePermission]
    required_scopes = {"GET": ["projects.read"], "POST": ["projects.write"]}

    def get_queryset(self):
        organization, _ = _organization_for_request(
            self.request, self.kwargs["organization_id"]
        )
        return _project_queryset(self.request).filter(organization=organization)

    @transaction.atomic
    def perform_create(self, serializer):
        organization, membership = _organization_for_request(
            self.request, self.kwargs["organization_id"]
        )
        if membership.role == Membership.Role.AUDITOR:
            raise PermissionDenied("Auditors have read-only access.")
        project = serializer.save(
            organization=organization,
            created_by=self.request.user,
        )
        record_event(
            organization=organization,
            actor=self.request.user,
            event_type="research_project.created",
            target_type="research_project",
            target_id=project.pk,
            request=self.request,
        )


class ResearchProjectDetailView(generics.RetrieveUpdateAPIView):
    serializer_class = ResearchProjectSerializer
    permission_classes = [permissions.IsAuthenticated, APIKeyScopePermission]
    required_scopes = {"GET": ["projects.read"], "PATCH": ["projects.write"]}
    http_method_names = ["get", "patch", "head", "options"]

    def get_queryset(self):
        return _project_queryset(self.request)

    @transaction.atomic
    def perform_update(self, serializer):
        project = self.get_object()
        membership = Membership.objects.filter(
            organization=project.organization,
            user=self.request.user,
            is_active=True,
        ).first()
        if membership is None or membership.role == Membership.Role.AUDITOR:
            raise PermissionDenied("Read-only membership.")
        updated = serializer.save()
        record_event(
            organization=updated.organization,
            actor=self.request.user,
            event_type="research_project.updated",
            target_type="research_project",
            target_id=updated.pk,
            request=self.request,
        )


class ProjectDatasetListCreateView(generics.ListCreateAPIView):
    serializer_class = ProjectDatasetSerializer
    permission_classes = [permissions.IsAuthenticated, APIKeyScopePermission]
    required_scopes = {"GET": ["projects.read"], "POST": ["projects.write"]}

    def get_project_and_membership(self):
        project = _project_queryset(self.request).filter(
            pk=self.kwargs["project_id"]
        ).select_related("organization").first()
        if project is None:
            raise NotFound("Research project not found.")
        membership = Membership.objects.filter(
            organization=project.organization,
            user=self.request.user,
            is_active=True,
        ).first()
        return project, membership

    def get_queryset(self):
        project, _ = self.get_project_and_membership()
        return ProjectDataset.objects.filter(project=project).select_related(
            "dataset_version", "dataset_version__dataset", "added_by"
        )

    @transaction.atomic
    def perform_create(self, serializer):
        project, membership = self.get_project_and_membership()
        if membership is None or membership.role == Membership.Role.AUDITOR:
            raise PermissionDenied("Read-only membership.")

        version_id = serializer.validated_data["dataset_version_id"]
        version = DatasetVersion.objects.filter(
            pk=version_id,
            dataset__organization=project.organization,
        ).select_related("dataset").first()
        if version is None:
            raise NotFound("Dataset version not found.")

        try:
            link = ProjectDataset.objects.create(
                project=project,
                dataset_version=version,
                added_by=self.request.user,
                purpose=serializer.validated_data.get("purpose", ""),
            )
        except (IntegrityError, DjangoValidationError) as exc:
            raise ValidationError(
                {"dataset_version_id": "This dataset version is already linked to the project."}
            ) from exc

        record_event(
            organization=project.organization,
            actor=self.request.user,
            event_type="research_project.dataset_linked",
            target_type="research_project",
            target_id=project.pk,
            request=self.request,
        )
        serializer.instance = link
