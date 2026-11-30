from django.urls import path

from .views import (
    ArtifactReviewDecisionView,
    ArtifactReviewDetailView,
    ArtifactPromotionRequestView,
    OrganizationArtifactReviewListView,
)

urlpatterns = [
    path(
        "organizations/<uuid:organization_id>/artifact-reviews/",
        OrganizationArtifactReviewListView.as_view(),
        name="artifact-review-list",
    ),
    path(
        "organizations/<uuid:organization_id>/artifact-reviews/<uuid:review_id>/",
        ArtifactReviewDetailView.as_view(),
        name="artifact-review-detail",
    ),
    path(
        "organizations/<uuid:organization_id>/artifact-reviews/<uuid:review_id>/promotions/",
        ArtifactPromotionRequestView.as_view(),
        name="artifact-promotion-request",
    ),
    path(
        "organizations/<uuid:organization_id>/artifact-reviews/<uuid:review_id>/decision/",
        ArtifactReviewDecisionView.as_view(),
        name="artifact-review-decision",
    ),
]
