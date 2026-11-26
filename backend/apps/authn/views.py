from apps.authn.permissions import APIKeyScopePermission
from django.utils import timezone
from django.db import transaction
from rest_framework import generics,permissions
from rest_framework.exceptions import NotFound,PermissionDenied
from rest_framework.response import Response
from rest_framework import status
from apps.organizations.models import Membership,Organization
from apps.audit.services import record_event
from .models import APIKey
from .serializers import APIKeyCreateSerializer,APIKeyMetadataSerializer
from .services import create_api_key

ADMIN_ROLES={Membership.Role.OWNER,Membership.Role.ADMIN}
def get_admin_org(request,org_id):
    org=Organization.objects.filter(pk=org_id).first()
    if not org: raise NotFound('Organisation not found.')
    membership=Membership.objects.filter(organization=org,user=request.user,is_active=True).first()
    if not membership or membership.role not in ADMIN_ROLES: raise NotFound('Organisation not found.')
    return org

class OrganizationAPIKeyListCreateView(generics.ListAPIView):
    serializer_class=APIKeyMetadataSerializer
    permission_classes=[permissions.IsAuthenticated,APIKeyScopePermission]
    allow_api_keys=False
    def get_org(self): return get_admin_org(self.request,self.kwargs['organization_id'])
    def get_queryset(self): return APIKey.objects.filter(organization=self.get_org()).select_related('user')
    @transaction.atomic
    def post(self,request,organization_id):
        org=get_admin_org(request,organization_id)
        serializer=APIKeyCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        key,token=create_api_key(organization=org,user=request.user,name=serializer.validated_data['name'],scopes=serializer.validated_data['scopes'],expires_at=serializer.validated_data.get('expires_at'))
        record_event(organization=org,actor=request.user,event_type='api_key.created',target_type='api_key',target_id=key.pk,request=request,metadata={'status':'active'})
        payload=APIKeyMetadataSerializer(key).data
        payload['token']=token
        return Response(payload,status=status.HTTP_201_CREATED)

class APIKeyRevokeView(generics.GenericAPIView):
    permission_classes=[permissions.IsAuthenticated,APIKeyScopePermission]
    allow_api_keys=False
    @transaction.atomic
    def post(self,request,key_id):
        key=APIKey.objects.filter(pk=key_id,organization__memberships__user=request.user,organization__memberships__is_active=True).first()
        if not key: raise NotFound('API key not found.')
        membership=Membership.objects.filter(organization=key.organization,user=request.user,is_active=True).first()
        if not membership or membership.role not in ADMIN_ROLES: raise NotFound('API key not found.')
        if key.revoked_at: return Response({'status':'already_revoked'},status=200)
        key.revoked_at=timezone.now()
        key.save(update_fields=['revoked_at'])
        record_event(organization=key.organization,actor=request.user,event_type='api_key.revoked',target_type='api_key',target_id=key.pk,request=request,metadata={'status':'revoked'})
        return Response({'status':'revoked'},status=200)
