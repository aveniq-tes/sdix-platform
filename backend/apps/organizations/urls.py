from django.urls import path
from .views import OrganizationListCreateView, OrganizationMembershipListView
urlpatterns = [path('', OrganizationListCreateView.as_view()), path('<uuid:organization_id>/members/', OrganizationMembershipListView.as_view())]
