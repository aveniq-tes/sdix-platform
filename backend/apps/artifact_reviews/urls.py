from django.urls import path
from .views import OrganizationArtifactReviewListView, ArtifactReviewDetailView, ArtifactReviewDecisionView

urlpatterns = [
    path("organizations/<uuid:organization_id>/artifact-reviews/", OrganizationArtifactReviewListView.as_view(), name="artifact-review-list"),
    path("artifact-reviews/<uuid:pk>/", ArtifactReviewDetailView.as_view(), name="artifact-review-detail"),
    path("artifact-reviews/<uuid:review_id>/decision/", ArtifactReviewDecisionView.as_view(), name="artifact-review-decision"),
]
