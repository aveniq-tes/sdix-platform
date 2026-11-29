from rest_framework import generics, permissions, status
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.response import Response

from apps.authn.models import APIKey
from apps.authn.permissions import APIKeyScopePermission
from apps.organizations.models import Membership
from apps.datasets.models import Dataset, DatasetVersion
from .models import PassportSnapshot
from .serializers import PassportSnapshotSerializer
from .services import create_passport_snapshot

ADMIN = {Membership.Role.OWNER, Membership.Role.ADMIN}


def get_dataset(request, dataset_id):
    queryset = Dataset.objects.filter(
        pk=dataset_id,
        organization__memberships__user=request.user,
        organization__memberships__is_active=True,
    )

    if isinstance(request.auth, APIKey):
        queryset = queryset.filter(
            organization_id=request.auth.organization_id
        )

    dataset = queryset.distinct().first()

    if not dataset:
        raise NotFound('Dataset not found.')

    return dataset


class DatasetPassportListCreateView(generics.GenericAPIView):
    serializer_class = PassportSnapshotSerializer
    permission_classes = [permissions.IsAuthenticated, APIKeyScopePermission]
    required_scopes = {
        'GET': ['passports.read'],
        'POST': ['passports.create'],
    }

    def get(self, request, dataset_id, version_id):
        dataset = get_dataset(request, dataset_id)

        version = DatasetVersion.objects.filter(
            pk=version_id,
            dataset=dataset,
        ).first()

        if not version:
            raise NotFound('Dataset version not found.')

        snapshots = PassportSnapshot.objects.filter(
            organization=dataset.organization,
            dataset_version=version,
        )

        return Response(
            PassportSnapshotSerializer(snapshots, many=True).data
        )

    def post(self, request, dataset_id, version_id):
        dataset = get_dataset(request, dataset_id)

        member = Membership.objects.filter(
            organization=dataset.organization,
            user=request.user,
            is_active=True,
        ).first()

        if not member or member.role not in ADMIN:
            raise PermissionDenied(
                'Only owners/admins may generate Passport snapshots.'
            )

        version = DatasetVersion.objects.filter(
            pk=version_id,
            dataset=dataset,
        ).first()

        if not version:
            raise NotFound('Dataset version not found.')

        snapshot = create_passport_snapshot(
            version=version,
            actor=request.user,
            request=request,
        )

        return Response(
            PassportSnapshotSerializer(snapshot).data,
            status=status.HTTP_201_CREATED,
        )


class PassportSnapshotDetailView(generics.RetrieveAPIView):
    serializer_class = PassportSnapshotSerializer
    permission_classes = [permissions.IsAuthenticated, APIKeyScopePermission]
    required_scopes = {'GET': ['passports.read']}

    def get_queryset(self):
        queryset = PassportSnapshot.objects.filter(
            organization__memberships__user=self.request.user,
            organization__memberships__is_active=True,
        )

        if isinstance(self.request.auth, APIKey):
            queryset = queryset.filter(
                organization_id=self.request.auth.organization_id
            )

        return queryset.distinct()
