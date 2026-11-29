from django.db import transaction
import logging
from rest_framework import generics,permissions,status
from rest_framework.throttling import AnonRateThrottle, UserRateThrottle, ScopedRateThrottle
from apps.authn.throttling import APIKeyRateThrottle
from rest_framework.exceptions import NotFound,PermissionDenied
from rest_framework.response import Response
from apps.authn.models import APIKey
from apps.authn.permissions import APIKeyScopePermission
from apps.organizations.models import Membership
from apps.datasets.models import Dataset,DatasetVersion
from apps.intake.models import Artifact
from apps.audit.services import record_event
from .models import Finding,FindingReview,InspectionRun
from .serializers import FindingReviewSerializer,FindingSerializer,InspectionRunSerializer
from .tasks import execute_inspection_task

logger=logging.getLogger(__name__)
WRITE_ROLES={Membership.Role.OWNER,Membership.Role.ADMIN,Membership.Role.MEMBER}


def api_key_organization_id(request):
    if isinstance(request.auth, APIKey):
        return request.auth.organization_id
    return None

def get_dataset(request,dataset_id):
    queryset = Dataset.objects.filter(
        pk=dataset_id,
        organization__memberships__user=request.user,
        organization__memberships__is_active=True,
    )

    key_org_id = api_key_organization_id(request)
    if key_org_id is not None:
        queryset = queryset.filter(organization_id=key_org_id)

    dataset = queryset.distinct().first()
    if not dataset:
        raise NotFound('Dataset not found.')
    return dataset

def get_run(request,run_id):
    queryset = InspectionRun.objects.filter(
        pk=run_id,
        organization__memberships__user=request.user,
        organization__memberships__is_active=True,
    )

    key_org_id = api_key_organization_id(request)
    if key_org_id is not None:
        queryset = queryset.filter(organization_id=key_org_id)

    run = queryset.distinct().first()
    if not run:
        raise NotFound('Inspection run not found.')
    return run

class InspectionRunListCreateView(generics.GenericAPIView):
    serializer_class=InspectionRunSerializer
    throttle_classes = [AnonRateThrottle, UserRateThrottle, APIKeyRateThrottle, ScopedRateThrottle]
    throttle_scope = "inspection"
    permission_classes=[permissions.IsAuthenticated,APIKeyScopePermission]
    required_scopes={'GET':['inspection.read'],'POST':['inspection.run']}
    def get(self,request,dataset_id,version_id):
        dataset=get_dataset(request,dataset_id)
        version=DatasetVersion.objects.filter(pk=version_id,dataset=dataset).first()
        if not version: raise NotFound('Dataset version not found.')
        runs=InspectionRun.objects.filter(dataset_version=version).select_related('artifact','requested_by')
        return Response(InspectionRunSerializer(runs,many=True).data)
    def post(self,request,dataset_id,version_id):
        dataset=get_dataset(request,dataset_id)
        membership=Membership.objects.filter(organization=dataset.organization,user=request.user,is_active=True).first()
        if not membership or membership.role not in WRITE_ROLES: raise PermissionDenied('This membership cannot start inspections.')
        version=DatasetVersion.objects.filter(pk=version_id,dataset=dataset).first()
        if not version: raise NotFound('Dataset version not found.')
        artifact=version.artifacts.filter(state=Artifact.State.CLEAN).order_by('-created_at').first()
        if not artifact: raise PermissionDenied('A scanner-clean artifact is required before inspection.')
        with transaction.atomic():
            run=InspectionRun.objects.create(organization=dataset.organization,dataset_version=version,artifact=artifact,requested_by=request.user,config={'max_bytes':20*1024*1024,'max_records':25000})
            record_event(organization=dataset.organization,actor=request.user,event_type='inspection.created',target_type='inspection_run',target_id=run.pk,request=request,metadata={'status':'queued'})

        # The record is committed before dispatch so the worker can reliably
        # load it. The request does not perform the inspection itself.
        try:
            execute_inspection_task.apply_async(args=[str(run.pk)],queue="inspections")
        except Exception:
            logger.exception("Failed to dispatch inspection run %s",run.pk)
            run.state=InspectionRun.State.FAILED
            run.error_code="worker_dispatch_failed"
            run.finished_at=__import__("django.utils.timezone",fromlist=["now"]).now()
            run.save(update_fields=["state","error_code","finished_at"])
            record_event(organization=dataset.organization,actor=request.user,event_type='inspection.failed',target_type='inspection_run',target_id=run.pk,request=request,metadata={'status':'failed','reason':'dispatch_failure'})
            return Response(InspectionRunSerializer(run).data,status=status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response(InspectionRunSerializer(run).data,status=status.HTTP_201_CREATED)

class InspectionRunDetailView(generics.RetrieveAPIView):
    serializer_class=InspectionRunSerializer
    permission_classes=[permissions.IsAuthenticated,APIKeyScopePermission]
    required_scopes={'GET':['inspection.read']}
    def get_queryset(self):
        queryset = InspectionRun.objects.filter(
            organization__memberships__user=self.request.user,
            organization__memberships__is_active=True,
        )

        key_org_id = api_key_organization_id(self.request)
        if key_org_id is not None:
            queryset = queryset.filter(organization_id=key_org_id)

        return queryset.select_related(
            'artifact',
            'dataset_version',
            'requested_by',
        ).distinct()

class InspectionFindingListView(generics.ListAPIView):
    serializer_class=FindingSerializer
    permission_classes=[permissions.IsAuthenticated,APIKeyScopePermission]
    required_scopes={'GET':['findings.read']}
    def get_queryset(self):
        run=get_run(self.request,self.kwargs['run_id'])
        return Finding.objects.filter(run=run)

class FindingReviewListCreateView(generics.ListCreateAPIView):
    serializer_class=FindingReviewSerializer
    permission_classes=[permissions.IsAuthenticated,APIKeyScopePermission]
    required_scopes={'GET':['findings.read'],'POST':['findings.review']}
    def get_finding(self):
        queryset = Finding.objects.filter(
            pk=self.kwargs['finding_id'],
            run__organization__memberships__user=self.request.user,
            run__organization__memberships__is_active=True,
        )

        key_org_id = api_key_organization_id(self.request)
        if key_org_id is not None:
            queryset = queryset.filter(run__organization_id=key_org_id)

        finding = queryset.distinct().first()
        if not finding:
            raise NotFound('Finding not found.')
        return finding
    def get_queryset(self):
        return FindingReview.objects.filter(finding=self.get_finding()).select_related('reviewer')
    def get_serializer_context(self):
        context=super().get_serializer_context();context['finding']=self.get_finding();return context
    @transaction.atomic
    def perform_create(self,serializer):
        finding=self.get_finding()
        review=serializer.save()
        record_event(organization=finding.run.organization,actor=self.request.user,event_type='finding.review.created',target_type='finding_review',target_id=review.pk,request=self.request,metadata={'status':review.status})
