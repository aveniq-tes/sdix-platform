from django.urls import path

from .download_views import ApprovedArtifactDownloadView
from .views import DatasetUploadView

urlpatterns = [
    path(
        "datasets/<uuid:dataset_id>/uploads/",
        DatasetUploadView.as_view(),
        name="dataset-upload",
    ),
    path(
        "organizations/<uuid:organization_id>/artifacts/<uuid:artifact_id>/download/",
        ApprovedArtifactDownloadView.as_view(),
        name="approved-artifact-download",
    ),
]
