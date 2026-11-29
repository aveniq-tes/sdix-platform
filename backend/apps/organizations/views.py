from rest_framework import generics, permissions
from rest_framework.exceptions import NotFound

from apps.authn.models import APIKey
from apps.authn.permissions import APIKeyScopePermission
from .models import Membership, Organization
from .serializers import MembershipSerializer, OrganizationSerializer


class OrganizationListCreateView(generics.ListCreateAPIView):
    required_scopes = {'GET': ['organizations.read']}
    serializer_class = OrganizationSerializer
    permission_classes = [permissions.IsAuthenticated, APIKeyScopePermission]

    def get_queryset(self):
        queryset = Organization.objects.filter(
            memberships__user=self.request.user,
            memberships__is_active=True,
        ).distinct()

        if isinstance(self.request.auth, APIKey):
            queryset = queryset.filter(
                pk=self.request.auth.organization_id
            )

        return queryset


class OrganizationMembershipListView(generics.ListAPIView):
    required_scopes = {'GET': ['organizations.read']}
    serializer_class = MembershipSerializer
    permission_classes = [permissions.IsAuthenticated, APIKeyScopePermission]

    def get_queryset(self):
        if isinstance(self.request.auth, APIKey):
            if str(self.kwargs['organization_id']) != str(
                self.request.auth.organization_id
            ):
                raise NotFound('Organization not found.')

        return Membership.objects.filter(
            organization_id=self.kwargs['organization_id'],
            organization__memberships__user=self.request.user,
            organization__memberships__is_active=True,
            is_active=True,
        ).select_related('user').distinct()
