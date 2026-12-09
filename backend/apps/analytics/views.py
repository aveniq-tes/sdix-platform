from rest_framework import permissions
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle
from rest_framework.views import APIView

from apps.authn.permissions import APIKeyScopePermission
from apps.authn.throttling import APIKeyRateThrottle

from .readiness import build_readiness_analytics
from .serializers import AnalyticsQuerySerializer
from .services import build_intake_analytics
from .tenancy import resolve_analytics_organization
from .throttling import AnalyticsRateThrottle
from .trust import build_trust_analytics


class _OrganizationAnalyticsView(APIView):
    """Shared, aggregate-only organization analytics request handling.

    Every response is bounded and aggregate-only. There is no page-number
    pagination because each payload is a fixed set of metrics, a bounded set of
    date buckets, and bounded fixed-choice breakdowns. Callers narrow the
    reporting period rather than paging through raw records.
    """

    permission_classes = [permissions.IsAuthenticated, APIKeyScopePermission]
    throttle_classes = [
        UserRateThrottle,
        APIKeyRateThrottle,
        AnalyticsRateThrottle,
    ]
    serializer_class = AnalyticsQuerySerializer
    builder = None

    def get(self, request, organization_id):
        organization = resolve_analytics_organization(request, organization_id)
        serializer = self.serializer_class(data=request.query_params)
        if not serializer.is_valid():
            return Response(serializer.errors, status=400)

        report = self.builder(
            organization=organization,
            **serializer.validated_data,
        )
        return Response(report)


class IntakeAnalyticsView(_OrganizationAnalyticsView):
    """Organization-scoped intake and inspection aggregate."""

    required_scopes = {
        "GET": {
            "analytics.read",
            "datasets.read",
            "inspection.read",
            "readiness.read",
        }
    }
    builder = staticmethod(build_intake_analytics)


class ReadinessAnalyticsView(_OrganizationAnalyticsView):
    """Organization-scoped readiness drill-down over stored assessments."""

    required_scopes = {
        "GET": {
            "analytics.read",
            "datasets.read",
            "inspection.read",
            "readiness.read",
        }
    }
    builder = staticmethod(build_readiness_analytics)


class TrustAnalyticsView(_OrganizationAnalyticsView):
    """Organization-scoped trust and evidence aggregate."""

    required_scopes = {
        "GET": {
            "analytics.read",
            "datasets.read",
            "claims.read",
        }
    }
    builder = staticmethod(build_trust_analytics)
