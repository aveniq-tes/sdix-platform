from django.urls import path
from .views import OrganizationAuditEventListView
urlpatterns = [path('organizations/<uuid:organization_id>/audit-events/',OrganizationAuditEventListView.as_view(),name='organization-audit-events')]
