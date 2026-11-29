from rest_framework.throttling import SimpleRateThrottle
from apps.authn.models import APIKey


class APIKeyRateThrottle(SimpleRateThrottle):
    """Limit each credential independently; non-API-key requests skip this bucket."""
    scope = "api_key"

    def get_cache_key(self, request, view):
        auth = getattr(request, "auth", None)
        if not isinstance(auth, APIKey):
            return None
        return self.cache_format % {"scope": self.scope, "ident": str(auth.pk)}
