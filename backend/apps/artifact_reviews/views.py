from django.db import transaction
from rest_framework import generics, permissions, serializers
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView
from apps.authn.models import APIKey
from apps.authn.permissions import APIKeyScopePermission
from apps.organizations.models import Membership, Organization
from apps.audit.services import record_event
from .models import ArtifactReview
from .serializers import ArtifactReviewSerializer
from .services import decide_review

REVIEWER_ROLES = {Membership.Role.OWNER, Membership.Role.ADMIN, Membership.Role.AUDITOR}

def _organization_membership(request, organization_id):
    org = Organization.objects.filter(pk=organization_id).first()
    if org is None:
        raise NotFound("Organization not found.")
    if isinstance(request.auth, APIKey) and request.auth.organization_id != org.pk:
        raise NotFound("Organization not found.")
    member = Membership.objects.filter(organization=org, user=request.user, is_active=True).first()
    if member is None:
        raise NotFound("Organization not found.")
    return org, member

def _review_queryset(request):
    qs = ArtifactReview.objects.filter(
        organization__memberships__user=request.user,
        organization__memberships__is_active=True,
    ).distinct().select_related("organization", "created_by").prefetch_related("events", "events__actor")
    if isinstance(request.auth, APIKey):
        qs = qs.filter(organization_id=request.auth.organization_id)
    return qs

class OrganizationArtifactReviewListView(generics.ListAPIView):
    required_scopes = {"GET": ["artifact_reviews.read"]}
    permission_classes = [permissions.IsAuthenticated, APIKeyScopePermission]
    serializer_class = ArtifactReviewSerializer
    def get_queryset(self):
        _organization_membership(self.request, self.kwargs["organization_id"])
        return _review_queryset(self.request).filter(organization_id=self.kwargs["organization_id"])

class ArtifactReviewDetailView(generics.RetrieveAPIView):
    required_scopes = {"GET": ["artifact_reviews.read"]}
    permission_classes = [permissions.IsAuthenticated, APIKeyScopePermission]
    serializer_class = ArtifactReviewSerializer
    lookup_field = "pk"
    def get_queryset(self):
        return _review_queryset(self.request)

class ArtifactReviewDecisionSerializer(serializers.Serializer):
    decision = serializers.ChoiceField(choices=["approve", "reject"])
    reason = serializers.CharField(max_length=4000, allow_blank=False, trim_whitespace=True)
    manifest_sha256 = serializers.RegexField(regex=r"^[0-9a-fA-F]{64}$")

class ArtifactReviewDecisionView(APIView):
    required_scopes = {"POST": ["artifact_reviews.write"]}
    permission_classes = [permissions.IsAuthenticated, APIKeyScopePermission]
    @transaction.atomic
    def post(self, request, review_id):
        serializer = ArtifactReviewDecisionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        review = _review_queryset(request).filter(pk=review_id).first()
        if review is None:
            raise NotFound("Artifact review not found.")
        membership = Membership.objects.filter(organization=review.organization,user=request.user,is_active=True).first()
        if membership is None or membership.role not in REVIEWER_ROLES:
            raise PermissionDenied("Active owner, administrator, or auditor role required.")
        updated, event = decide_review(
            review_id=review.pk, actor=request.user,
            decision=serializer.validated_data["decision"],
            reason=serializer.validated_data["reason"],
            manifest_sha256=serializer.validated_data["manifest_sha256"],
        )
        record_event(
            organization=review.organization, actor=request.user,
            event_type=f"artifact_review.api_{serializer.validated_data['decision']}",
            target_type="artifact_review", target_id=review.pk, request=request,
            metadata={"manifest_sha256": review.manifest_sha256},
        )
        return Response(ArtifactReviewSerializer(updated).data, status=200)
