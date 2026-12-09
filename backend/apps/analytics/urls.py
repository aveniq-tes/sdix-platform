from django.urls import path

from .views import (
    IntakeAnalyticsView,
    ReadinessAnalyticsView,
    TrustAnalyticsView,
)


urlpatterns = [
    path(
        "organizations/<uuid:organization_id>/analytics/intake/",
        IntakeAnalyticsView.as_view(),
        name="organization-intake-analytics",
    ),
    path(
        "organizations/<uuid:organization_id>/analytics/readiness/",
        ReadinessAnalyticsView.as_view(),
        name="organization-readiness-analytics",
    ),
    path(
        "organizations/<uuid:organization_id>/analytics/trust/",
        TrustAnalyticsView.as_view(),
        name="organization-trust-analytics",
    ),
]
