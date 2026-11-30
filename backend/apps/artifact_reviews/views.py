from django.core.exceptions import PermissionDenied as DjangoPermissionDenied, ValidationError as DjangoValidationError
from rest_framework import generics, permissions, status
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.authn.models import APIKey
from apps.authn.permissions import APIKeyScopePermission
from apps.organizations.models import Membership, Organization

from .models import ArtifactReview, ArtifactPromotion
from .serializers import (ArtifactReviewDecisionSerializer, ArtifactReviewListSerializer, ArtifactReviewSerializer, ArtifactPromotionRequestSerializer, ArtifactPromotionSerializer)
from .services import decide_review
from .promotion_services import request_promotion

PRIVILEGED_ROLES = {
    Membership.Role.OWNER,
    Membership.Role.ADMIN,
    Membership.Role.AUDITOR,
}


def _organization_for_request(request, organization_id):
    organization = Organization.objects.filter(pk=organization_id).first()
    if organization is None:
        raise NotFound("Organization not found.")
    if isinstance(request.auth, APIKey) and request.auth.organization_id != organization.pk:
        raise NotFound("Organization not found.")
    membership = Membership.objects.filter(
        organization=organization,
        user=request.user,
        is_active=True,
        role__in=PRIVILEGED_ROLES,
    ).first()
    if membership is None:
        raise NotFound("Organization not found.")
    return organization


class OrganizationArtifactReviewListView(generics.ListAPIView):
    serializer_class = ArtifactReviewListSerializer
    permission_classes = [permissions.IsAuthenticated, APIKeyScopePermission]
    required_scopes = {"GET": ["artifact_reviews.read"]}

    def get_queryset(self):
        organization = _organization_for_request(
            self.request, self.kwargs["organization_id"]
        )
        queryset = ArtifactReview.objects.filter(organization=organization).select_related(
            "created_by"
        ).prefetch_related("events", "events__actor", "files")
        status_filter = self.request.query_params.get("status")
        if status_filter:
            allowed = {choice[0] for choice in ArtifactReview.Status.choices}
            if status_filter not in allowed:
                raise ValidationError({"status": "Unknown review status."})
            queryset = queryset.filter(status=status_filter)
        return queryset


class ArtifactReviewDetailView(generics.RetrieveAPIView):
    serializer_class = ArtifactReviewSerializer
    permission_classes = [permissions.IsAuthenticated, APIKeyScopePermission]
    required_scopes = {"GET": ["artifact_reviews.read"]}
    lookup_field = "id"
    lookup_url_kwarg = "review_id"

    def get_queryset(self):
        organization = _organization_for_request(
            self.request, self.kwargs["organization_id"]
        )
        return ArtifactReview.objects.filter(organization=organization).select_related(
            "created_by"
        ).prefetch_related("events", "events__actor")


class ArtifactReviewDecisionView(APIView):
    permission_classes = [permissions.IsAuthenticated, APIKeyScopePermission]
    required_scopes = {"POST": ["artifact_reviews.write"]}

    def post(self, request, organization_id, review_id):
        organization = _organization_for_request(request, organization_id)
        review = ArtifactReview.objects.filter(
            organization=organization, pk=review_id
        ).first()
        if review is None:
            raise NotFound("Artifact review not found.")

        serializer = ArtifactReviewDecisionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            decided, _event = decide_review(
                review_id=review.pk,
                actor=request.user,
                decision=serializer.validated_data["decision"],
                reason=serializer.validated_data["reason"],
                manifest_sha256=serializer.validated_data["manifest_sha256"],
            )
        except DjangoPermissionDenied as exc:
            raise PermissionDenied(str(exc)) from exc
        except DjangoValidationError as exc:
            raise ValidationError(getattr(exc, "message_dict", exc.messages)) from exc

        return Response(
            ArtifactReviewSerializer(decided).data,
            status=status.HTTP_200_OK,
        )


class ArtifactPromotionRequestView(APIView):
    permission_classes = [permissions.IsAuthenticated, APIKeyScopePermission]
    required_scopes = {"POST": ["artifact_promotions.write"]}

    def post(self, request, organization_id, review_id):
        organization = _organization_for_request(request, organization_id)
        review = ArtifactReview.objects.filter(
            organization=organization, pk=review_id
        ).first()
        if review is None:
            raise NotFound("Artifact review not found.")

        serializer = ArtifactPromotionRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        try:
            promotion, created = request_promotion(
                review_id=review.pk,
                actor=request.user,
                destination_type=data["destination_type"],
                destination_id=data["destination_id"],
                idempotency_key=data["idempotency_key"],
                manifest_sha256=data["manifest_sha256"],
                rationale=data.get("rationale", ""),
            )
        except DjangoPermissionDenied as exc:
            raise PermissionDenied(str(exc)) from exc
        except DjangoValidationError as exc:
            raise ValidationError(getattr(exc, "message_dict", exc.messages)) from exc

        return Response(
            ArtifactPromotionSerializer(promotion).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )
