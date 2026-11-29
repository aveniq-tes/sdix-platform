from django.db import transaction
from rest_framework import generics,permissions,status
from rest_framework.exceptions import NotFound,PermissionDenied
from rest_framework.response import Response
from apps.authn.models import APIKey
from apps.authn.permissions import APIKeyScopePermission
from apps.organizations.models import Membership
from apps.datasets.models import DatasetVersion
from apps.audit.services import record_event
from .models import ReadinessAssessment
from .serializers import ReadinessRequestSerializer,ReadinessAssessmentSerializer
from .services import create_assessment_record
ADMIN={Membership.Role.OWNER,Membership.Role.ADMIN}
class DatasetVersionReadinessView(generics.GenericAPIView):
 permission_classes=[permissions.IsAuthenticated,APIKeyScopePermission]
 required_scopes={"GET":["readiness.read"],"POST":["readiness.create"]}
 def get_version(self):
  versions=DatasetVersion.objects.filter(pk=self.kwargs["version_id"],dataset_id=self.kwargs["dataset_id"],dataset__organization__memberships__user=self.request.user,dataset__organization__memberships__is_active=True)
  if isinstance(self.request.auth, APIKey):
   versions=versions.filter(dataset__organization_id=self.request.auth.organization_id)
  v=versions.select_related("dataset","dataset__organization").distinct().first()
  if not v:raise NotFound("Dataset version not found.")
  return v
 def get(self,request,dataset_id,version_id):
  v=self.get_version()
  records=ReadinessAssessment.objects.filter(dataset_version=v).select_related("requested_by","subject_user")
  return Response(ReadinessAssessmentSerializer(records,many=True).data)
 @transaction.atomic
 def post(self,request,dataset_id,version_id):
  v=self.get_version()
  membership=Membership.objects.filter(organization=v.dataset.organization,user=request.user,is_active=True).first()
  if not membership or membership.role==Membership.Role.AUDITOR:raise PermissionDenied("Read-only membership cannot create assessments.")
  serializer=ReadinessRequestSerializer(data=request.data);serializer.is_valid(raise_exception=True)
  subject=serializer.validated_data.get("subject_user",request.user)
  if subject.pk!=request.user.pk and membership.role not in ADMIN:raise PermissionDenied("Only owners/admins may assess on behalf of another user.")
  if not Membership.objects.filter(organization=v.dataset.organization,user=subject,is_active=True).exists():raise PermissionDenied("Assessment subject must be an active organisation member.")
  assessment=create_assessment_record(version=v,actor=request.user,subject=subject,purpose=serializer.validated_data["purpose"],declared_context=serializer.validated_data.get("declared_context",{}))
  record_event(organization=v.dataset.organization,actor=request.user,event_type="readiness.assessed",target_type="readiness_assessment",target_id=assessment.pk,request=request,metadata={"status":assessment.outcome})
  return Response(ReadinessAssessmentSerializer(assessment).data,status=status.HTTP_201_CREATED)
class ReadinessAssessmentDetailView(generics.RetrieveAPIView):
 serializer_class=ReadinessAssessmentSerializer
 permission_classes=[permissions.IsAuthenticated,APIKeyScopePermission]
 required_scopes={"GET":["readiness.read"]}
 def get_queryset(self):
  assessments=ReadinessAssessment.objects.filter(organization__memberships__user=self.request.user,organization__memberships__is_active=True)
  if isinstance(self.request.auth, APIKey):
   assessments=assessments.filter(organization_id=self.request.auth.organization_id)
  return assessments.select_related("dataset_version","requested_by","subject_user").distinct()
