from django.conf import settings
from django.contrib import admin
from django.core.cache import cache
from django.db import connection
from django.http import JsonResponse
from django.urls import include, path
import uuid


def health_live(request):
    """Liveness: Django can respond; deliberately avoids dependency checks."""
    return JsonResponse({"status": "ok", "service": "sdix-platform"})


def health_ready(request):
    """Readiness: verify the database and configured cache can be reached."""
    checks = {}

    try:
        connection.ensure_connection()
        checks["database"] = "ok"
    except Exception:
        checks["database"] = "error"

    cache_probe_key = f"sdix-health-probe-{uuid.uuid4().hex}"
    try:
        cache.set(cache_probe_key, "ok", timeout=5)
        if cache.get(cache_probe_key) != "ok":
            raise RuntimeError("Cache probe did not return expected value.")
        cache.delete(cache_probe_key)
        checks["cache"] = "ok"
    except Exception:
        checks["cache"] = "error"
        try:
            cache.delete(cache_probe_key)
        except Exception:
            pass

    ready = all(value == "ok" for value in checks.values())
    return JsonResponse(
        {
            "status": "ready" if ready else "not_ready",
            "service": "sdix-platform",
            "checks": checks,
        },
        status=200 if ready else 503,
    )


# Backwards-compatible health endpoint: retain existing liveness semantics.
health_check = health_live

urlpatterns = [
    # Django Admin is mounted at a configurable, non-default prefix. This is
    # obscurity only; admin authentication and permissions are unchanged.
    path(f"{settings.DJANGO_ADMIN_PATH}/", admin.site.urls),
    path("mini-admin/", include("apps.mini_admin.urls")),
    path("health/", health_live, name="health"),
    path("health/live/", health_live, name="health-live"),
    path("health/ready/", health_ready, name="health-ready"),
    path("api/v1/organizations/", include("apps.organizations.urls")),
    path("api/v1/", include("apps.datasets.urls")),
    path("api/v1/", include("apps.projects.urls")),
    path("api/v1/", include("apps.research_activity.urls")),
    path("api/v1/", include("apps.research_execution.urls")),
    path("api/v1/", include("apps.audit.urls")),
    path("api/v1/", include("apps.intake.urls")),
    path("api/v1/", include("apps.evidence.urls")),
    path("api/v1/", include("apps.policy.urls")),
    path("api/v1/", include("apps.inspection.urls")),
    path("api/v1/", include("apps.passport.urls")),
    path("api/v1/", include("apps.authn.urls")),
    path("api/v1/", include("apps.readiness.urls")),
    path("api/v1/", include("apps.lineage.urls")),
    path("api/v1/", include("apps.transformations.urls")),
]
