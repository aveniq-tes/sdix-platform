from django.db import transaction
from rest_framework import generics,permissions,status
from rest_framework.exceptions import NotFound,PermissionDenied
from rest_framework.response import Response
from apps.authn.models import APIKey
from apps.authn.permissions import APIKeyScopePermission
from apps.organizations.models import Membership,Organization
from apps.audit.services import record_event
from .models import PolicyChangeSimulation
from .change_serializers import PolicyChangeRequestSerializer,PolicyChangeSimulationSerializer
from .change_simulator import simulate_policy_change
ADMIN={Membership.Role.OWNER,Membership.Role.ADMIN}
def get_admin_org(request,org_id):
 org=Organization.objects.filter(pk=org_id).first()
 if not org:raise NotFound("Organisation not found.")
 if isinstance(request.auth,APIKey) and request.auth.organization_id!=org.pk:raise NotFound("Organisation not found.")
 member=Membership.objects.filter(organization=org,user=request.user,is_active=True,role__in=ADMIN).first()
 if not member:raise NotFound("Organisation not found.")
 return org
class PolicyChangeSimulationListCreateView(generics.GenericAPIView):
 permission_classes=[permissions.IsAuthenticated,APIKeyScopePermission]
 required_scopes={"GET":["policy.change.read"],"POST":["policy.change.simulate"]}
 def get(self,request,organization_id):
  org=get_admin_org(request,organization_id)
  qs=PolicyChangeSimulation.objects.filter(organization=org).select_related("dataset","requested_by","subject_user","target_grant")[:50]
  return Response(PolicyChangeSimulationSerializer(qs,many=True).data)
 @transaction.atomic
 def post(self,request,organization_id):
  org=get_admin_org(request,organization_id)
  s=PolicyChangeRequestSerializer(data=request.data,context={"organization":org});s.is_valid(raise_exception=True)
  values=s.validated_data
  if values["operation"]=="revoke" and values.get("target_grant") and values["target_grant"].subject_organization_id and values.get("subject_user"):
   if not Membership.objects.filter(organization=values["target_grant"].subject_organization,user=values["subject_user"],is_active=True).exists():raise PermissionDenied("Selected subject must be an active member of the grantee organisation.")
  simulation=simulate_policy_change(organization=org,actor=request.user,values=values)
  record_event(organization=org,actor=request.user,event_type="policy.change.simulated",target_type="policy_change_simulation",target_id=simulation.pk,request=request,metadata={"status":simulation.operation})
  return Response(PolicyChangeSimulationSerializer(simulation).data,status=status.HTTP_201_CREATED)
class PolicyChangeSimulationDetailView(generics.RetrieveAPIView):
 serializer_class=PolicyChangeSimulationSerializer
 permission_classes=[permissions.IsAuthenticated,APIKeyScopePermission]
 required_scopes={"GET":["policy.change.read"]}
 def get_queryset(self):
  qs=PolicyChangeSimulation.objects.filter(organization__memberships__user=self.request.user,organization__memberships__is_active=True,organization__memberships__role__in=ADMIN).select_related("dataset","requested_by","subject_user","target_grant").distinct()
  if isinstance(self.request.auth,APIKey):qs=qs.filter(organization=self.request.auth.organization)
  return qs
