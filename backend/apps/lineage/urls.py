from django.urls import path
from .views import DatasetLineageView,LineageEventListView,OrganizationDatasetMappingView\nfrom .coverage import LineageCoverageReportView
urlpatterns=[
 path("lineage",LineageEventListView.as_view(),name="openlineage-events-no-slash"),
 path("lineage/",LineageEventListView.as_view(),name="openlineage-events"),
 path("organizations/<uuid:organization_id>/lineage/events/",LineageEventListView.as_view(),name="organization-lineage-events"),
 path("organizations/<uuid:organization_id>/lineage/dataset-mappings/",OrganizationDatasetMappingView.as_view(),name="lineage-dataset-mappings"),\n path("organizations/<uuid:organization_id>/lineage/coverage/",LineageCoverageReportView.as_view(),name="lineage-coverage-report"),
 path("datasets/<uuid:dataset_id>/lineage/",DatasetLineageView.as_view(),name="dataset-lineage"),
]
