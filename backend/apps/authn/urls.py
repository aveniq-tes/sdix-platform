from django.urls import path
from .views import APIKeyRevokeView,OrganizationAPIKeyListCreateView
urlpatterns=[
 path('organizations/<uuid:organization_id>/api-keys/',OrganizationAPIKeyListCreateView.as_view(),name='organization-api-keys'),
 path('api-keys/<uuid:key_id>/revoke/',APIKeyRevokeView.as_view(),name='api-key-revoke'),
]
