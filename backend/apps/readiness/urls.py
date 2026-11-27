from django.urls import path
from .views import DatasetVersionReadinessView,ReadinessAssessmentDetailView
urlpatterns=[
 path("datasets/<uuid:dataset_id>/versions/<uuid:version_id>/readiness-assessments/",DatasetVersionReadinessView.as_view(),name="dataset-version-readiness"),
 path("readiness-assessments/<uuid:pk>/",ReadinessAssessmentDetailView.as_view(),name="readiness-assessment-detail"),
]
