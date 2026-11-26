from apps.authn.permissions import APIKeyScopePermission
from rest_framework import generics, permissions
from .models import Membership, Organization
from .serializers import MembershipSerializer, OrganizationSerializer

class OrganizationListCreateView(generics.ListCreateAPIView):
    required_scopes = {'GET': ['organizations.read']}
    serializer_class = OrganizationSerializer
    permission_classes = [permissions.IsAuthenticated, APIKeyScopePermission]
    def get_queryset(self):
        return Organization.objects.filter(memberships__user=self.request.user, memberships__is_active=True).distinct()

class OrganizationMembershipListView(generics.ListAPIView):
    required_scopes = {'GET': ['organizations.read']}
    serializer_class = MembershipSerializer
    permission_classes = [permissions.IsAuthenticated, APIKeyScopePermission]
    def get_queryset(self):
        return Membership.objects.filter(organization_id=self.kwargs['organization_id'], organization__memberships__user=self.request.user, organization__memberships__is_active=True, is_active=True).select_related('user').distinct()
