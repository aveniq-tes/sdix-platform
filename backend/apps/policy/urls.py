from django.urls import path

from .change_views import PolicyChangeSimulationDetailView, PolicyChangeSimulationListCreateView
from .views import (
    DatasetPolicyCheckView,
    DatasetPolicySimulationView,
    GrantEventListCreateView,
    OrganizationGrantListCreateView,
)

urlpatterns = [
    path("organizations/<uuid:organization_id>/grants/", OrganizationGrantListCreateView.as_view(), name="organization-grants"),
    path("grants/<uuid:grant_id>/events/", GrantEventListCreateView.as_view(), name="grant-events"),
    path("datasets/<uuid:dataset_id>/policy-checks/", DatasetPolicyCheckView.as_view(), name="dataset-policy-check"),
    path("datasets/<uuid:dataset_id>/policy-simulations/", DatasetPolicySimulationView.as_view(), name="dataset-policy-simulation"),
    path("organizations/<uuid:organization_id>/policy-change-simulations/", PolicyChangeSimulationListCreateView.as_view(), name="policy-change-simulation-list-create"),
    path("policy-change-simulations/<uuid:pk>/", PolicyChangeSimulationDetailView.as_view(), name="policy-change-simulation-detail"),
]
