from rest_framework.throttling import SimpleRateThrottle


class AnalyticsRateThrottle(SimpleRateThrottle):
    scope = "analytics"

    def get_cache_key(self, request, view):
        api_key = request.auth
        if api_key is not None and getattr(api_key, "pk", None) is not None:
            identity = f"api-key:{api_key.pk}"
        else:
            identity = f"user:{request.user.pk}"
        return self.cache_format % {
            "scope": self.scope,
            "ident": identity,
        }