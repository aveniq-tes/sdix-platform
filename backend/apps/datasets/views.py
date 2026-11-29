from apps.authn.models import APIKey
from apps.authn.permissions import APIKeyScopePermission
from django.db import transaction
from django.db.models import Max
from rest_framework import generics, permissions
from rest_framework.exceptions import NotFound, PermissionDenied
from apps.organizations.models import Membership, Organization
from .models import Dataset, DatasetVersion
from .serializers import DatasetSerializer, DatasetVersionSerializer
from apps.audit.services import record_event


def api_key_organization_id(request):
    if isinstance(request.auth, APIKey):
        return request.auth.organization_id
    return None


class OrganizationDatasetListCreateView(generics.ListCreateAPIView):
    required_scopes = {
        'GET': ['datasets.read'],
        'POST': ['datasets.write'],
    }
    serializer_class = DatasetSerializer
    permission_classes = [permissions.IsAuthenticated, APIKeyScopePermission]

    def organization_and_membership(self):
        org = Organization.objects.filter(
            pk=self.kwargs['organization_id']
        ).first()

        if org is None:
            raise NotFound('Organization not found.')

        key_org_id = api_key_organization_id(self.request)
        if key_org_id is not None and org.pk != key_org_id:
            raise NotFound('Organization not found.')

        membership = Membership.objects.filter(
            organization=org,
            user=self.request.user,
            is_active=True,
        ).first()

        if not membership:
            raise NotFound('Organization not found.')

        if (
            self.request.method == 'POST'
            and membership.role == Membership.Role.AUDITOR
        ):
            raise PermissionDenied('Auditors have read-only access.')

        return org, membership

    def get_queryset(self):
        org, _ = self.organization_and_membership()
        return Dataset.objects.filter(
            organization=org
        ).select_related('created_by', 'organization')

    @transaction.atomic
    def perform_create(self, serializer):
        org, _ = self.organization_and_membership()

        obj = serializer.save(
            organization=org,
            created_by=self.request.user,
        )

        record_event(
            organization=org,
            actor=self.request.user,
            event_type='dataset.created',
            target_type='dataset',
            target_id=obj.pk,
            request=self.request,
            metadata={
                'status': obj.status,
                'tag_count': len(obj.tags),
            },
        )


class DatasetDetailView(generics.RetrieveUpdateAPIView):
    required_scopes = {
        'GET': ['datasets.read'],
        'PATCH': ['datasets.write'],
    }
    serializer_class = DatasetSerializer
    permission_classes = [permissions.IsAuthenticated, APIKeyScopePermission]
    http_method_names = ['get', 'patch', 'head', 'options']

    def get_queryset(self):
        queryset = Dataset.objects.filter(
            organization__memberships__user=self.request.user,
            organization__memberships__is_active=True,
        ).distinct()

        key_org_id = api_key_organization_id(self.request)
        if key_org_id is not None:
            queryset = queryset.filter(organization_id=key_org_id)

        return queryset

    @transaction.atomic
    def perform_update(self, serializer):
        obj = self.get_object()

        member = Membership.objects.filter(
            organization=obj.organization,
            user=self.request.user,
            is_active=True,
        ).first()

        if not member or member.role == Membership.Role.AUDITOR:
            raise PermissionDenied('Read-only membership.')

        obj = serializer.save()

        record_event(
            organization=obj.organization,
            actor=self.request.user,
            event_type='dataset.updated',
            target_type='dataset',
            target_id=obj.pk,
            request=self.request,
            metadata={
                'changed_fields': list(serializer.validated_data.keys()),
            },
        )


class DatasetVersionListCreateView(generics.ListCreateAPIView):
    required_scopes = {
        'GET': ['datasets.read'],
        'POST': ['datasets.write'],
    }
    serializer_class = DatasetVersionSerializer
    permission_classes = [permissions.IsAuthenticated, APIKeyScopePermission]

    def get_dataset_and_membership(self):
        queryset = Dataset.objects.filter(
            pk=self.kwargs['dataset_id'],
            organization__memberships__user=self.request.user,
            organization__memberships__is_active=True,
        ).distinct()

        key_org_id = api_key_organization_id(self.request)
        if key_org_id is not None:
            queryset = queryset.filter(organization_id=key_org_id)

        ds = queryset.first()

        if ds is None:
            raise NotFound('Dataset not found.')

        member = Membership.objects.filter(
            organization=ds.organization,
            user=self.request.user,
            is_active=True,
        ).first()

        if (
            self.request.method == 'POST'
            and member.role == Membership.Role.AUDITOR
        ):
            raise PermissionDenied('Auditors cannot create versions.')

        return ds, member

    def get_queryset(self):
        ds, _ = self.get_dataset_and_membership()
        return DatasetVersion.objects.filter(
            dataset=ds
        ).select_related('created_by')

    @transaction.atomic
    def perform_create(self, serializer):
        ds, _ = self.get_dataset_and_membership()

        # Lock the parent dataset in PostgreSQL to serialize version allocation.
        ds = Dataset.objects.select_for_update().get(pk=ds.pk)

        latest = ds.versions.aggregate(
            max_number=Max('version_number')
        )['max_number'] or 0

        version = serializer.save(
            dataset=ds,
            created_by=self.request.user,
            version_number=latest + 1,
        )

        record_event(
            organization=ds.organization,
            actor=self.request.user,
            event_type='dataset.version.created',
            target_type='dataset_version',
            target_id=version.pk,
            request=self.request,
            metadata={
                'version_number': version.version_number,
            },
        )
