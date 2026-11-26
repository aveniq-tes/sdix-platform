from django.urls import path
from .views import DatasetPassportListCreateView,PassportSnapshotDetailView
urlpatterns=[
 path('datasets/<uuid:dataset_id>/versions/<uuid:version_id>/passports/',DatasetPassportListCreateView.as_view(),name='dataset-passports'),
 path('passports/<uuid:pk>/',PassportSnapshotDetailView.as_view(),name='passport-detail'),
]
