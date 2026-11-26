from django.urls import path
from .views import DatasetPolicyCheckView,GrantEventListCreateView,OrganizationGrantListCreateView
urlpatterns=[
 path('organizations/<uuid:organization_id>/grants/',OrganizationGrantListCreateView.as_view(),name='organization-grants'),
 path('grants/<uuid:grant_id>/events/',GrantEventListCreateView.as_view(),name='grant-events'),
 path('datasets/<uuid:dataset_id>/policy-checks/',DatasetPolicyCheckView.as_view(),name='dataset-policy-check'),
]
