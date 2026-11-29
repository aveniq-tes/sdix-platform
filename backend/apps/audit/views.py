from apps.authn.permissions import APIKeyScopePermission
from rest_framework import generics, permissions
from rest_framework.exceptions import NotFound
from apps.organizations.models import Membership, Organization
from .models import AuditEvent
from .serializers import AuditEventSerializer
from apps.authn.models import APIKey

class OrganizationAuditEventListView(generics.ListAPIView):
    required_scopes = {'GET': ['audit.read']}
    serializer_class = AuditEventSerializer
    permission_classes = [permissions.IsAuthenticated, APIKeyScopePermission]
    def get_queryset(self):
        org = Organization.objects.filter(pk=self.kwargs['organization_id']).first()
        if not org: raise NotFound('Organization not found.')
        if isinstance(self.request.auth, APIKey):
            if org.pk != self.request.auth.organization_id:
                raise NotFound('Organization not found.')
        membership = Membership.objects.filter(organization=org,user=self.request.user,is_active=True).first()
        if not membership or membership.role not in {Membership.Role.OWNER,Membership.Role.ADMIN,Membership.Role.AUDITOR}:
            raise NotFound('Organization not found.')
        return AuditEvent.objects.filter(organization=org).select_related('actor')
