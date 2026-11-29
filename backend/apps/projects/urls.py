from django.urls import path

from .views import (
    OrganizationProjectListCreateView,
    ProjectDatasetListCreateView,
    ResearchProjectDetailView,
)

urlpatterns = [
    path(
        "organizations/<uuid:organization_id>/projects/",
        OrganizationProjectListCreateView.as_view(),
        name="research-project-list",
    ),
    path(
        "projects/<uuid:pk>/",
        ResearchProjectDetailView.as_view(),
        name="research-project-detail",
    ),
    path(
        "projects/<uuid:project_id>/datasets/",
        ProjectDatasetListCreateView.as_view(),
        name="research-project-datasets",
    ),
]
