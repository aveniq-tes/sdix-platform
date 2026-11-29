from django.urls import path

from .views import ResearchActivityDetailView, ResearchActivityListCreateView
from .snapshot_views import ReproducibilitySnapshotDetailView, ReproducibilitySnapshotListCreateView

urlpatterns = [
    path("projects/<uuid:project_id>/activities/", ResearchActivityListCreateView.as_view(), name="research-activity-list"),
    path("projects/<uuid:project_id>/activities/<uuid:pk>/", ResearchActivityDetailView.as_view(), name="research-activity-detail"),
    path("projects/<uuid:project_id>/snapshots/", ReproducibilitySnapshotListCreateView.as_view(), name="research-snapshot-list"),
    path("projects/<uuid:project_id>/snapshots/<uuid:snapshot_id>/", ReproducibilitySnapshotDetailView.as_view(), name="research-snapshot-detail"),
]
