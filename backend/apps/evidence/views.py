from apps.authn.models import APIKey
from apps.authn.permissions import APIKeyScopePermission
from django.db import transaction
from rest_framework import generics,permissions
from rest_framework.exceptions import NotFound,PermissionDenied
from apps.organizations.models import Membership,Organization
from apps.audit.services import record_event
from .models import Claim,ClaimAssessment,ClaimEvidenceLink
from .serializers import ClaimSerializer,ClaimAssessmentSerializer,ClaimEvidenceLinkSerializer,EvidenceItemSerializer

REVIEW_ROLES={Membership.Role.OWNER,Membership.Role.ADMIN,Membership.Role.AUDITOR}
WRITE_ROLES={Membership.Role.OWNER,Membership.Role.ADMIN,Membership.Role.MEMBER}

def api_key_organization_id(request):
    if isinstance(request.auth, APIKey):
        return request.auth.organization_id
    return None

def get_org_membership(request, organization_id):
    org = Organization.objects.filter(pk=organization_id).first()
    if not org:
        raise NotFound('Organisation not found.')

    key_org_id = api_key_organization_id(request)
    if key_org_id is not None and org.pk != key_org_id:
        raise NotFound('Organisation not found.')

    membership = Membership.objects.filter(
        organization=org,
        user=request.user,
        is_active=True,
    ).first()

    if not membership:
        raise NotFound('Organisation not found.')

    return org, membership

def get_claim_for_user(request, claim_id):
    queryset = Claim.objects.filter(
        pk=claim_id,
        organization__memberships__user=request.user,
        organization__memberships__is_active=True,
    )

    key_org_id = api_key_organization_id(request)
    if key_org_id is not None:
        queryset = queryset.filter(organization_id=key_org_id)

    claim = queryset.distinct().first()
    if not claim:
        raise NotFound('Claim not found.')
    return claim

class OrganizationClaimListCreateView(generics.ListCreateAPIView):
    required_scopes = {'GET': ['claims.read'], 'POST': ['claims.write']}
    serializer_class=ClaimSerializer
    permission_classes=[permissions.IsAuthenticated,APIKeyScopePermission]
    def get_org_membership(self): return get_org_membership(self.request,self.kwargs['organization_id'])

    def get_queryset(self):
        org,_=self.get_org_membership()
        return Claim.objects.filter(organization=org).select_related('dataset','dataset_version','created_by')
    def get_serializer_context(self):
        context=super().get_serializer_context(); context['organization']=self.get_org_membership()[0]; return context
    @transaction.atomic
    def perform_create(self,serializer):
        org,member=self.get_org_membership()
        if member.role not in WRITE_ROLES: raise PermissionDenied('This membership is read-only.')
        claim=serializer.save()
        record_event(organization=org,actor=self.request.user,event_type='claim.created',target_type='claim',target_id=claim.pk,request=self.request,metadata={'status':'submitted'})

class ClaimDetailView(generics.RetrieveAPIView):
    required_scopes = {'GET': ['claims.read']}
    serializer_class=ClaimSerializer
    permission_classes=[permissions.IsAuthenticated,APIKeyScopePermission]
    def get_queryset(self):
        queryset = Claim.objects.filter(
            organization__memberships__user=self.request.user,
            organization__memberships__is_active=True,
        )

        key_org_id = api_key_organization_id(self.request)

        if key_org_id is not None:
            queryset = queryset.filter(organization_id=key_org_id)

        return queryset.select_related(
            'dataset',
            'dataset_version',
            'created_by',
        ).distinct()

class ClaimEvidenceListCreateView(generics.ListCreateAPIView):
    required_scopes = {'GET': ['claims.read'], 'POST': ['evidence.write']}
    serializer_class=ClaimEvidenceLinkSerializer
    def get_serializer_class(self):
        return EvidenceItemSerializer if self.request.method=='POST' else ClaimEvidenceLinkSerializer
    permission_classes=[permissions.IsAuthenticated,APIKeyScopePermission]
    def get_claim(self): return get_claim_for_user(self.request,self.kwargs['claim_id'])

    def get_queryset(self):
        claim = self.get_claim()

        return (
            ClaimEvidenceLink.objects
            .filter(claim=claim)
            .select_related(
                'evidence',
                'created_by',
                'evidence__created_by',
            )
            .order_by('-created_at', '-id')
        )

    def get_serializer_context(self):
        context=super().get_serializer_context(); context['claim']=self.get_claim(); return context
    @transaction.atomic
    def perform_create(self,serializer):
        claim=self.get_claim()
        member=Membership.objects.filter(organization=claim.organization,user=self.request.user,is_active=True).first()
        if not member or member.role not in WRITE_ROLES: raise PermissionDenied('This membership cannot add evidence.')
        evidence=serializer.save()
        record_event(organization=claim.organization,actor=self.request.user,event_type='claim.evidence.added',target_type='evidence_item',target_id=evidence.pk,request=self.request,metadata={'status':'submitted'})

class ClaimAssessmentListCreateView(generics.ListCreateAPIView):
    required_scopes = {'GET': ['claims.read'], 'POST': ['reviews.write']}
    serializer_class=ClaimAssessmentSerializer
    permission_classes=[permissions.IsAuthenticated,APIKeyScopePermission]
    def get_claim(self): return get_claim_for_user(self.request,self.kwargs['claim_id'])
    def get_queryset(self):
        claim=self.get_claim()
        return ClaimAssessment.objects.filter(claim=claim).select_related('reviewer')
    def get_serializer_context(self):
        context=super().get_serializer_context(); context['claim']=self.get_claim(); return context
    @transaction.atomic
    def perform_create(self,serializer):
        claim=self.get_claim()
        member=Membership.objects.filter(organization=claim.organization,user=self.request.user,is_active=True).first()
        if not member or member.role not in REVIEW_ROLES: raise PermissionDenied('Only authorised reviewers may assess claims.')
        assessment=serializer.save()
        record_event(organization=claim.organization,actor=self.request.user,event_type='claim.assessed',target_type='claim_assessment',target_id=assessment.pk,request=self.request,metadata={'status':assessment.status})
