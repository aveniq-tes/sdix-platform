from urllib.parse import urlsplit

from django.core.exceptions import ImproperlyConfigured


def validate_production_infrastructure(*, debug, database_url, redis_url):
    if debug:
        return

    if not database_url:
        raise ImproperlyConfigured(
            "DATABASE_URL must be configured outside debug mode."
        )
    if not database_url.lower().startswith(("postgres://", "postgresql://")):
        raise ImproperlyConfigured(
            "DATABASE_URL must point to PostgreSQL outside debug mode."
        )
    if not redis_url:
        raise ImproperlyConfigured(
            "REDIS_URL must be configured outside debug mode."
        )
    parsed_redis_url = urlsplit(redis_url)
    if (
        parsed_redis_url.scheme not in {"redis", "rediss"}
        or not parsed_redis_url.hostname
    ):
        raise ImproperlyConfigured(
            "REDIS_URL must be a valid redis:// or rediss:// URL outside debug mode."
        )