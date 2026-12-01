from pathlib import Path
import os

import dj_database_url
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
REPOSITORY_ROOT = BASE_DIR.parent

# Load local environment configuration. Production environments should inject
# variables through their platform's secret/environment management.
load_dotenv(REPOSITORY_ROOT / ".env")

DEBUG = os.getenv("DJANGO_DEBUG", "false").strip().lower() in {"1", "true", "yes"}
SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", "")

if not SECRET_KEY:
    if not DEBUG:
        raise RuntimeError("DJANGO_SECRET_KEY must be configured when DEBUG is false.")
    SECRET_KEY = "local-development-only-insecure-key"

# Values that are public in this repository's example files or in Django's
# own templates must never be accepted outside development.
_PLACEHOLDER_SECRET_PREFIXES = (
    "local-development",
    "replace-with",
    "django-insecure",
    "changeme",
    "change-me",
)
if not DEBUG and (
    SECRET_KEY.lower().startswith(_PLACEHOLDER_SECRET_PREFIXES) or len(SECRET_KEY) < 32
):
    raise RuntimeError(
        "DJANGO_SECRET_KEY must be a unique random value of at least 32 characters "
        "(generate one with: python -c \"import secrets; print(secrets.token_urlsafe(50))\")."
    )

ALLOWED_HOSTS = [
    host.strip()
    for host in os.getenv(
        "DJANGO_ALLOWED_HOSTS",
        "localhost,127.0.0.1" if DEBUG else "",
    ).split(",")
    if host.strip()
]
if not DEBUG and not ALLOWED_HOSTS:
    raise RuntimeError("DJANGO_ALLOWED_HOSTS must be configured in production.")
if not DEBUG and "*" in ALLOWED_HOSTS:
    raise RuntimeError("DJANGO_ALLOWED_HOSTS must list explicit hostnames; '*' is not allowed in production.")

CSRF_TRUSTED_ORIGINS = [
    origin.strip()
    for origin in os.getenv("DJANGO_CSRF_TRUSTED_ORIGINS", "").split(",")
    if origin.strip()
]

# Production HTTPS/security controls. Enable HTTPS redirect by default outside
# development; deployments behind a trusted proxy must configure its SSL header.
SECURE_SSL_REDIRECT = os.getenv(
    "SDIX_SECURE_SSL_REDIRECT", "false" if DEBUG else "true"
).strip().lower() in {"1", "true", "yes"}
SECURE_PROXY_SSL_HEADER = (
    ("HTTP_X_FORWARDED_PROTO", "https")
    if os.getenv("SDIX_TRUST_PROXY_SSL_HEADER", "false").strip().lower()
    in {"1", "true", "yes"}
    else None
)
# Orchestrator health probes usually speak plain HTTP to the pod; redirecting
# them to HTTPS would make every probe fail. Health responses carry no secrets.
SECURE_REDIRECT_EXEMPT = [r"^health/"]
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
SESSION_COOKIE_HTTPONLY = True
# Sessions only back the admin and browser-based access; keep them short-lived.
SESSION_COOKIE_AGE = int(os.getenv("SDIX_SESSION_COOKIE_AGE", str(12 * 60 * 60)))
CSRF_COOKIE_HTTPONLY = os.getenv(
    "SDIX_CSRF_COOKIE_HTTPONLY", "false"
).strip().lower() in {"1", "true", "yes"}
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
SECURE_HSTS_SECONDS = int(os.getenv("SDIX_HSTS_SECONDS", "31536000" if not DEBUG else "0"))
SECURE_HSTS_INCLUDE_SUBDOMAINS = os.getenv(
    "SDIX_HSTS_INCLUDE_SUBDOMAINS", "false"
).strip().lower() in {"1", "true", "yes"}
SECURE_HSTS_PRELOAD = os.getenv(
    "SDIX_HSTS_PRELOAD", "false"
).strip().lower() in {"1", "true", "yes"}
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin"

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "apps.organizations",
    "apps.datasets",
    "apps.projects",
    "apps.research_activity",
    "apps.research_execution",
    "apps.audit",
    "apps.intake",
    "apps.evidence",
    "apps.policy",
    "apps.inspection",
    "apps.passport",
    "apps.authn",
    "apps.readiness",
    "apps.lineage",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "config.middleware.RequestBodyLimitMiddleware",
    "config.middleware.APIResponseHeadersMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

# Use PostgreSQL when DATABASE_URL is supplied; otherwise retain SQLite
# for lightweight local development and bootstrap/testing.
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()

if DATABASE_URL:
    DATABASES = {
        "default": dj_database_url.parse(
            DATABASE_URL,
            conn_max_age=60,
            conn_health_checks=True,
            # TLS to the database is mandatory outside development. Local
            # development databases (for example a Docker Postgres) can opt out.
            ssl_require=os.getenv(
                "SDIX_DATABASE_SSL_REQUIRE", "false" if DEBUG else "true"
            ).strip().lower() in {"1", "true", "yes"},
        )
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 12},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

_private_upload_root = os.getenv("SDIX_PRIVATE_UPLOAD_ROOT", "").strip()
SDIX_PRIVATE_UPLOAD_ROOT = Path(_private_upload_root) if _private_upload_root else REPOSITORY_ROOT / "private_uploads"
SDIX_MAX_UPLOAD_BYTES = int(os.getenv("SDIX_MAX_UPLOAD_BYTES", str(20 * 1024 * 1024)))
# Ceiling for non-multipart (JSON) request bodies, enforced by
# config.middleware.RequestBodyLimitMiddleware before any parsing happens.
SDIX_MAX_REQUEST_BODY_BYTES = int(os.getenv("SDIX_MAX_REQUEST_BODY_BYTES", str(2 * 1024 * 1024)))
DATA_UPLOAD_MAX_MEMORY_SIZE = SDIX_MAX_UPLOAD_BYTES
DATA_UPLOAD_MAX_NUMBER_FILES = 1
DATA_UPLOAD_MAX_NUMBER_FIELDS = 10
FILE_UPLOAD_MAX_MEMORY_SIZE = 2_500_000

SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"
SECURE_REFERRER_POLICY = "same-origin"

# Put API-key auth first so invalid/expired Bearer credentials receive a
# proper 401 challenge instead of being converted to 403 by session auth.
AUTHENTICATION_CLASSES = [
    "apps.authn.authentication.APIKeyAuthentication",
    "rest_framework.authentication.SessionAuthentication",
]
if DEBUG:
    AUTHENTICATION_CLASSES.insert(2, "rest_framework.authentication.BasicAuthentication")

# Shared cache is required for reliable throttling across multiple workers/instances.
# Redis is optional for local development; production should configure REDIS_URL.
REDIS_URL = os.getenv("REDIS_URL", "").strip()
if REDIS_URL:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": REDIS_URL,
            "TIMEOUT": 300,
        }
    }
else:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "sdix-local-throttle-cache",
            "TIMEOUT": 300,
        }
    }

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": AUTHENTICATION_CLASSES,
    "DEFAULT_RENDERER_CLASSES": [
        "rest_framework.renderers.JSONRenderer",
    ],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 25,
    "DEFAULT_THROTTLE_CLASSES": [
        "rest_framework.throttling.AnonRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
        "apps.authn.throttling.APIKeyRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {
        "anon": os.getenv("SDIX_THROTTLE_ANON_RATE", "30/min"),
        "user": os.getenv("SDIX_THROTTLE_USER_RATE", "120/min"),
        "api_key": os.getenv("SDIX_THROTTLE_API_KEY_RATE", "240/min"),
        "inspection": os.getenv("SDIX_THROTTLE_INSPECTION_RATE", "5/min"),
    },
    # Fail closed: a view that forgets to declare permissions must not be
    # readable anonymously. Every current view declares its own.
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
        "apps.authn.permissions.APIKeyScopePermission",
    ],
    "EXCEPTION_HANDLER": "config.exceptions.api_exception_handler",
}

LOG_LEVEL = os.getenv("SDIX_LOG_LEVEL", "INFO").strip().upper()
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "standard": {"format": "%(asctime)s %(levelname)s %(name)s: %(message)s"},
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "standard"},
    },
    "root": {"handlers": ["console"], "level": LOG_LEVEL},
    "loggers": {
        # Request bodies, credentials and dataset contents are never logged.
        "django.request": {"handlers": ["console"], "level": "WARNING", "propagate": False},
        "django.security": {"handlers": ["console"], "level": "WARNING", "propagate": False},
    },
}

SDIX_CLAMAV_HOST = os.getenv('SDIX_CLAMAV_HOST', '127.0.0.1')
SDIX_CLAMAV_PORT = int(os.getenv('SDIX_CLAMAV_PORT', '3310'))
SDIX_CLAMAV_TIMEOUT = float(os.getenv('SDIX_CLAMAV_TIMEOUT', '120'))

# Background task infrastructure. Redis is also the shared cache in deployments.
CELERY_BROKER_URL = os.getenv("CELERY_BROKER_URL", REDIS_URL or "redis://127.0.0.1:6379/1")
CELERY_RESULT_BACKEND = os.getenv("CELERY_RESULT_BACKEND", REDIS_URL or "redis://127.0.0.1:6379/2")
CELERY_TASK_IGNORE_RESULT = True
CELERY_TASK_SERIALIZER = "json"
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_RESULT_SERIALIZER = "json"
CELERY_TASK_TRACK_STARTED = True
CELERY_TASK_ACKS_LATE = True
CELERY_TASK_REJECT_ON_WORKER_LOST = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_TASK_SOFT_TIME_LIMIT = int(os.getenv("SDIX_CELERY_TASK_SOFT_TIME_LIMIT", "240"))
CELERY_TASK_TIME_LIMIT = int(os.getenv("SDIX_CELERY_TASK_TIME_LIMIT", "300"))
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True

# Inspection jobs use an explicit queue so worker capacity can be scaled separately.
CELERY_TASK_ROUTES = {
    "sdix.inspection.execute": {"queue": "inspections"},
    "sdix.worker.healthcheck": {"queue": "inspections"},
    "sdix.inspection.recover_stale": {"queue": "inspections"},
    "sdix.inspection.dispatch_outbox": {"queue": "inspections"},
    # Malware scanning has its own queue so it can be scaled and isolated.
    "sdix.intake.scan_artifact": {"queue": "scanning"},
    "sdix.intake.dispatch_scan_outbox": {"queue": "scanning"},
    "sdix.intake.recover_stale_scans": {"queue": "scanning"},
}

# Recheck abandoned running inspections once per minute. The recovery task
# only re-dispatches jobs whose 10-minute execution lease has expired.
CELERY_BEAT_SCHEDULE = {
    "recover-stale-inspections-every-minute": {
        "task": "sdix.inspection.recover_stale",
        "schedule": 60.0,
    },
    "dispatch-inspection-outbox-every-15-seconds": {
        "task": "sdix.inspection.dispatch_outbox",
        "schedule": 15.0,
    },
    "dispatch-scan-outbox-every-15-seconds": {
        "task": "sdix.intake.dispatch_scan_outbox",
        "schedule": 15.0,
    },
    "recover-stale-scans-every-minute": {
        "task": "sdix.intake.recover_stale_scans",
        "schedule": 60.0,
    },
}
