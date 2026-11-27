from django.contrib import admin
from django.http import JsonResponse
from django.urls import include, path


def health_check(request):
    return JsonResponse({"status": "ok", "service": "sdix-platform"})


urlpatterns = [
    path("admin/", admin.site.urls),
    path("health/", health_check, name="health"),
    path("api/v1/organizations/", include("apps.organizations.urls")),
    path("api/v1/", include("apps.datasets.urls")),
    path("api/v1/", include("apps.audit.urls")),
    path("api/v1/", include("apps.intake.urls")),
    path("api/v1/", include("apps.evidence.urls")),
    path("api/v1/", include("apps.policy.urls")),
    path("api/v1/", include("apps.inspection.urls")),
    path("api/v1/", include("apps.passport.urls")),
    path("api/v1/", include("apps.authn.urls")),
    path("api/v1/", include("apps.readiness.urls")),
    path("api/v1/", include("apps.lineage.urls")),
]
