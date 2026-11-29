from django.urls import path

from .operations import InspectionOperationsView
from .views import (
    FindingReviewListCreateView,
    InspectionFindingListView,
    InspectionRunDetailView,
    InspectionRunListCreateView,
)

urlpatterns = [
    path(
        "operations/inspections/",
        InspectionOperationsView.as_view(),
        name="inspection-operations",
    ),
    path(
        "datasets/<uuid:dataset_id>/versions/<uuid:version_id>/inspection-runs/",
        InspectionRunListCreateView.as_view(),
        name="inspection-runs",
    ),
    path(
        "inspection-runs/<uuid:pk>/",
        InspectionRunDetailView.as_view(),
        name="inspection-run-detail",
    ),
    path(
        "inspection-runs/<uuid:run_id>/findings/",
        InspectionFindingListView.as_view(),
        name="inspection-findings",
    ),
    path(
        "findings/<uuid:finding_id>/reviews/",
        FindingReviewListCreateView.as_view(),
        name="finding-reviews",
    ),
]
