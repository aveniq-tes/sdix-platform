from django.urls import path

from .views import ResearchActivityDetailView, ResearchActivityListCreateView

urlpatterns = [
    path(
        "projects/<uuid:project_id>/activities/",
        ResearchActivityListCreateView.as_view(),
        name="research-activity-list",
    ),
    path(
        "projects/<uuid:project_id>/activities/<uuid:pk>/",
        ResearchActivityDetailView.as_view(),
        name="research-activity-detail",
    ),
]
