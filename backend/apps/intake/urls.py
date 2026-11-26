from django.urls import path
from .views import DatasetUploadView
urlpatterns=[path('datasets/<uuid:dataset_id>/uploads/',DatasetUploadView.as_view(),name='dataset-upload')]
