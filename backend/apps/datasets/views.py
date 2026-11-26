from django.db import transaction
from django.db.models import Max
from rest_framework import generics, permissions
from rest_framework.exceptions import NotFound, PermissionDenied
from apps.organizations.models import Membership, Organization
from .models import Dataset, DatasetVersion
from .serializers import DatasetSerializer, DatasetVersionSerializer

class OrganizationDatasetListCreateView(generics.ListCreateAPIView):
    serializer_class = DatasetSerializer
    permission_classes = [permissions.IsAuthenticated]
    def organization_and_membership(self):
        org = Organization.objects.filter(pk=self.kwargs['organization_id']).first()
        if org is None: raise NotFound('Organization not found.')
        membership = Membership.objects.filter(organization=org,user=self.request.user,is_active=True).first()
        if not membership: raise NotFound('Organization not found.')
        if self.request.method == 'POST' and membership.role == Membership.Role.AUDITOR:
            raise PermissionDenied('Auditors have read-only access.')
        return org, membership
    def get_queryset(self):
        org, _ = self.organization_and_membership()
        return Dataset.objects.filter(organization=org).select_related('created_by','organization')
    def perform_create(self, serializer):
        org, _ = self.organization_and_membership()
        serializer.save(organization=org,created_by=self.request.user)

class DatasetDetailView(generics.RetrieveUpdateAPIView):
    serializer_class = DatasetSerializer
    permission_classes = [permissions.IsAuthenticated]
    http_method_names = ['get','patch','head','options']
    def get_queryset(self):
        return Dataset.objects.filter(organization__memberships__user=self.request.user,organization__memberships__is_active=True).distinct()
    def perform_update(self, serializer):
        obj = self.get_object()
        member = Membership.objects.filter(organization=obj.organization,user=self.request.user,is_active=True).first()
        if not member or member.role == Membership.Role.AUDITOR: raise PermissionDenied('Read-only membership.')
        serializer.save()

class DatasetVersionListCreateView(generics.ListCreateAPIView):
    serializer_class = DatasetVersionSerializer
    permission_classes = [permissions.IsAuthenticated]
    def get_dataset_and_membership(self):
        ds = Dataset.objects.filter(pk=self.kwargs['dataset_id'],organization__memberships__user=self.request.user,organization__memberships__is_active=True).distinct().first()
        if ds is None: raise NotFound('Dataset not found.')
        member = Membership.objects.filter(organization=ds.organization,user=self.request.user,is_active=True).first()
        if self.request.method == 'POST' and member.role == Membership.Role.AUDITOR: raise PermissionDenied('Auditors cannot create versions.')
        return ds, member
    def get_queryset(self):
        ds, _ = self.get_dataset_and_membership()
        return DatasetVersion.objects.filter(dataset=ds).select_related('created_by')
    @transaction.atomic
    def perform_create(self, serializer):
        ds, _ = self.get_dataset_and_membership()
        # Lock the parent dataset in PostgreSQL to serialize version allocation.
        ds = Dataset.objects.select_for_update().get(pk=ds.pk)
        latest = ds.versions.aggregate(max_number=Max('version_number'))['max_number'] or 0
        serializer.save(dataset=ds,created_by=self.request.user,version_number=latest+1)
