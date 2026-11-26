from django.urls import path
from .views import ClaimAssessmentListCreateView,ClaimDetailView,ClaimEvidenceListCreateView,OrganizationClaimListCreateView
urlpatterns=[
 path('organizations/<uuid:organization_id>/claims/',OrganizationClaimListCreateView.as_view(),name='organization-claims'),
 path('claims/<uuid:pk>/',ClaimDetailView.as_view(),name='claim-detail'),
 path('claims/<uuid:claim_id>/evidence/',ClaimEvidenceListCreateView.as_view(),name='claim-evidence'),
 path('claims/<uuid:claim_id>/assessments/',ClaimAssessmentListCreateView.as_view(),name='claim-assessments'),
]
