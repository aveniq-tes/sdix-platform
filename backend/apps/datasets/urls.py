from django.urls import path
from .views import DatasetDetailView, DatasetVersionListCreateView, OrganizationDatasetListCreateView
urlpatterns = [
 path('organizations/<uuid:organization_id>/datasets/',OrganizationDatasetListCreateView.as_view()),
 path('datasets/<uuid:pk>/',DatasetDetailView.as_view()),
 path('datasets/<uuid:dataset_id>/versions/',DatasetVersionListCreateView.as_view()),
]
