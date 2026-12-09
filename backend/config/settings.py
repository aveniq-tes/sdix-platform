from pathlib import Path
import os
import sys

import dj_database_url
from botocore.config import Config
from dotenv import load_dotenv
from django.templatetags.static import static
from django.urls import reverse_lazy

from config.admin_path import resolve_admin_path, validate_admin_paths
from config.deployment_config import validate_production_infrastructure
from config.mini_admin_config import (
    resolve_google_oauth_config,
    resolve_positive_int,
)
from config.storage_config import validate_s3_storage_config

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

if not DEBUG and SECRET_KEY == "local-development-only-insecure-key":
    raise RuntimeError("A secure DJANGO_SECRET_KEY is required for non-debug environments.")

# Secret, independently configurable paths. These are obscurity only; both
# interfaces continue to enforce their own authentication and permissions.
# Production must configure both current paths through its secret manager.
_path_generator = sys.argv[1:2] and sys.argv[1] in {
    "generate_admin_path",
    "generate_mini_admin_path",
}
_admin_path_raw = os.getenv("DJANGO_ADMIN_PATH", "")
_mini_admin_path_raw = os.getenv("MINI_ADMIN_PATH", "")
if not DEBUG and _path_generator:
    # Generator commands must import settings before generated paths can be
    # configured. All normal production commands still fail closed.
    _admin_path_raw = _admin_path_raw or "sdix-bootstrap-django-admin-path"
    _mini_admin_path_raw = _mini_admin_path_raw or "sdix-bootstrap-mini-admin-path"
DJANGO_ADMIN_PATH = resolve_admin_path(
    _admin_path_raw,
    debug=DEBUG,
    secret_key=SECRET_KEY,
)
MINI_ADMIN_PATH = resolve_admin_path(
    _mini_admin_path_raw,
    debug=DEBUG,
    secret_key=f"{SECRET_KEY}:mini-admin",
    setting_name="MINI_ADMIN_PATH",
    development_prefix="dev-mini-admin",
)
DJANGO_ADMIN_PREVIOUS_PATH = resolve_admin_path(
    os.getenv("DJANGO_ADMIN_PREVIOUS_PATH", ""),
    debug=DEBUG,
    secret_key=SECRET_KEY,
    setting_name="DJANGO_ADMIN_PREVIOUS_PATH",
    allow_empty=True,
    allow_legacy_alias=True,
)
MINI_ADMIN_PREVIOUS_PATH = resolve_admin_path(
    os.getenv("MINI_ADMIN_PREVIOUS_PATH", ""),
    debug=DEBUG,
    secret_key=f"{SECRET_KEY}:mini-admin-previous",
    setting_name="MINI_ADMIN_PREVIOUS_PATH",
    allow_empty=True,
    allow_legacy_alias=True,
)
validate_admin_paths(
    DJANGO_ADMIN_PATH,
    MINI_ADMIN_PATH,
    DJANGO_ADMIN_PREVIOUS_PATH,
    MINI_ADMIN_PREVIOUS_PATH,
)
del _admin_path_raw, _mini_admin_path_raw, _path_generator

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

CSRF_TRUSTED_ORIGINS = [
    origin.strip()
    for origin in os.getenv("DJANGO_CSRF_TRUSTED_ORIGINS", "").split(",")
    if origin.strip()
]

# Mini admin authentication. The mini admin uses its own signed, path-scoped
# cookie so it never logs the browser into Django Admin and vice versa.
MINI_ADMIN_SESSION_IDLE_SECONDS = resolve_positive_int(
    os.getenv("MINI_ADMIN_SESSION_IDLE_SECONDS", "1800"),
    setting_name="MINI_ADMIN_SESSION_IDLE_SECONDS",
)
MINI_ADMIN_SESSION_ABSOLUTE_SECONDS = resolve_positive_int(
    os.getenv("MINI_ADMIN_SESSION_ABSOLUTE_SECONDS", "28800"),
    setting_name="MINI_ADMIN_SESSION_ABSOLUTE_SECONDS",
)
MINI_ADMIN_LOGIN_MAX_ATTEMPTS = resolve_positive_int(
    os.getenv("MINI_ADMIN_LOGIN_MAX_ATTEMPTS", "5"),
    setting_name="MINI_ADMIN_LOGIN_MAX_ATTEMPTS",
)
MINI_ADMIN_LOGIN_LOCKOUT_SECONDS = resolve_positive_int(
    os.getenv("MINI_ADMIN_LOGIN_LOCKOUT_SECONDS", "900"),
    setting_name="MINI_ADMIN_LOGIN_LOCKOUT_SECONDS",
)
DJANGO_ADMIN_SESSION_IDLE_SECONDS = resolve_positive_int(
    os.getenv("DJANGO_ADMIN_SESSION_IDLE_SECONDS", "1800"),
    setting_name="DJANGO_ADMIN_SESSION_IDLE_SECONDS",
)
DJANGO_ADMIN_SESSION_ABSOLUTE_SECONDS = resolve_positive_int(
    os.getenv("DJANGO_ADMIN_SESSION_ABSOLUTE_SECONDS", "28800"),
    setting_name="DJANGO_ADMIN_SESSION_ABSOLUTE_SECONDS",
)
DJANGO_ADMIN_LOGIN_MAX_ATTEMPTS = resolve_positive_int(
    os.getenv("DJANGO_ADMIN_LOGIN_MAX_ATTEMPTS", "5"),
    setting_name="DJANGO_ADMIN_LOGIN_MAX_ATTEMPTS",
)
DJANGO_ADMIN_LOGIN_LOCKOUT_SECONDS = resolve_positive_int(
    os.getenv("DJANGO_ADMIN_LOGIN_LOCKOUT_SECONDS", "900"),
    setting_name="DJANGO_ADMIN_LOGIN_LOCKOUT_SECONDS",
)
MINI_ADMIN_COOKIE_SECURE = os.getenv(
    "MINI_ADMIN_COOKIE_SECURE", "false" if DEBUG else "true"
).strip().lower() in {"1", "true", "yes"}
MINI_ADMIN_COOKIE_SAMESITE = "Lax"
MINI_ADMIN_MFA_ENCRYPTION_KEY = os.getenv(
    "MINI_ADMIN_MFA_ENCRYPTION_KEY", ""
).strip()
if not DEBUG and not MINI_ADMIN_MFA_ENCRYPTION_KEY:
    raise RuntimeError(
        "MINI_ADMIN_MFA_ENCRYPTION_KEY must be configured outside debug mode."
    )
MINI_ADMIN_MFA_CHALLENGE_SECONDS = resolve_positive_int(
    os.getenv("MINI_ADMIN_MFA_CHALLENGE_SECONDS", "300"),
    setting_name="MINI_ADMIN_MFA_CHALLENGE_SECONDS",
)
MINI_ADMIN_MFA_MAX_ATTEMPTS = resolve_positive_int(
    os.getenv("MINI_ADMIN_MFA_MAX_ATTEMPTS", "5"),
    setting_name="MINI_ADMIN_MFA_MAX_ATTEMPTS",
)
MINI_ADMIN_MFA_LOCKOUT_SECONDS = resolve_positive_int(
    os.getenv("MINI_ADMIN_MFA_LOCKOUT_SECONDS", "900"),
    setting_name="MINI_ADMIN_MFA_LOCKOUT_SECONDS",
)
MINI_ADMIN_MFA_RECOVERY_CODE_COUNT = resolve_positive_int(
    os.getenv("MINI_ADMIN_MFA_RECOVERY_CODE_COUNT", "10"),
    setting_name="MINI_ADMIN_MFA_RECOVERY_CODE_COUNT",
)
if MINI_ADMIN_MFA_RECOVERY_CODE_COUNT > 20:
    raise RuntimeError("MINI_ADMIN_MFA_RECOVERY_CODE_COUNT cannot exceed 20.")

_google_oauth = resolve_google_oauth_config(
    debug=DEBUG,
    mini_admin_path=MINI_ADMIN_PATH,
    client_id=os.getenv("GOOGLE_OAUTH_CLIENT_ID", ""),
    client_secret=os.getenv("GOOGLE_OAUTH_CLIENT_SECRET", ""),
    redirect_uri=os.getenv("GOOGLE_OAUTH_REDIRECT_URI", ""),
    enabled_raw=os.getenv("MINI_ADMIN_GOOGLE_ENABLED", ""),
    allowed_domains_raw=os.getenv("MINI_ADMIN_GOOGLE_ALLOWED_DOMAINS", ""),
    timeout_raw=os.getenv("MINI_ADMIN_GOOGLE_TIMEOUT_SECONDS", "10"),
    state_seconds_raw=os.getenv("MINI_ADMIN_OAUTH_STATE_SECONDS", "600"),
)
MINI_ADMIN_GOOGLE_ENABLED = _google_oauth["enabled"]
MINI_ADMIN_GOOGLE_ALLOWED_DOMAINS = _google_oauth["allowed_domains"]
MINI_ADMIN_GOOGLE_TIMEOUT_SECONDS = _google_oauth["timeout_seconds"]
MINI_ADMIN_OAUTH_STATE_SECONDS = _google_oauth["state_seconds"]
GOOGLE_OAUTH_CLIENT_ID = _google_oauth["client_id"]
GOOGLE_OAUTH_CLIENT_SECRET = _google_oauth["client_secret"]
GOOGLE_OAUTH_REDIRECT_URI = _google_oauth["redirect_uri"]
del _google_oauth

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
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
SESSION_COOKIE_HTTPONLY = True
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
    # Unfold must come before django.contrib.admin.
    "unfold",
    "unfold.contrib.filters",
    "unfold.contrib.forms",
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
    "apps.transformations",
    "apps.analytics.apps.AnalyticsConfig",
    "apps.mini_admin",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "config.middleware.RequestBodyLimitMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "apps.mini_admin.middleware.DjangoAdminSecurityMiddleware",
    "apps.mini_admin.middleware.MiniAdminAuthMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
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

# Django Admin theme. Unfold wraps the existing admin without changing its
# authentication, permissions, CSRF or session behavior.
UNFOLD = {
    "SITE_TITLE": "SDIX Administration",
    "SITE_HEADER": "SDIX",
    "SITE_SUBHEADER": "Research data platform",
    "SITE_URL": "/",
    "SITE_SYMBOL": "science",
    "SHOW_HISTORY": True,
    "SHOW_VIEW_ON_SITE": False,
    "SHOW_BACK_BUTTON": True,
    "BORDER_RADIUS": "6px",
    "DASHBOARD_CALLBACK": (
        "apps.mini_admin.dashboard_analytics.django_admin_dashboard_callback"
    ),
    "SIDEBAR": {
        "show_all_applications": True,
        "navigation": [
            {
                "title": "SDIX",
                "separator": True,
                "items": [
                    {
                        "title": "Analytics & Intelligence",
                        "icon": "monitoring",
                        "link": reverse_lazy("admin_analytics"),
                        "permission": (
                            "apps.mini_admin.dashboard_analytics."
                            "django_admin_analytics_permission"
                        ),
                    }
                ],
            }
        ],
    },
    # SDIX motion layer. Decorative only; respects prefers-reduced-motion.
    "STYLES": [
        lambda request: static("sdix_admin/admin-animations.css"),
        lambda request: static("sdix_admin/admin-analytics.css"),
    ],
    "SCRIPTS": [
        lambda request: static("sdix_admin/admin-interactions.js"),
    ],
    "COLORS": {
        "primary": {
            "50": "#eff6ff",
            "100": "#dbeafe",
            "200": "#bfdbfe",
            "300": "#93c5fd",
            "400": "#60a5fa",
            "500": "#3b82f6",
            "600": "#2563eb",
            "700": "#1d4ed8",
            "800": "#1e40af",
            "900": "#1e3a8a",
            "950": "#172554",
        },
    },
}

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

# Use PostgreSQL when DATABASE_URL is supplied; otherwise retain SQLite
# for lightweight local development and bootstrap/testing.
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
REDIS_URL = os.getenv("REDIS_URL", "").strip()

DATABASE_SSL_REQUIRE = os.getenv("DATABASE_SSL_REQUIRE", "true").strip().lower() in {
    "1",
    "true",
    "yes",
}
validate_production_infrastructure(
    debug=DEBUG,
    database_url=DATABASE_URL,
    redis_url=REDIS_URL,
)

if DATABASE_URL:
    database_url_is_postgres = DATABASE_URL.lower().startswith(("postgres://", "postgresql://"))
    DATABASES = {
        "default": dj_database_url.parse(
            DATABASE_URL,
            conn_max_age=60,
            conn_health_checks=True,
            **({"ssl_require": DATABASE_SSL_REQUIRE} if database_url_is_postgres else {}),
        )
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }

# Optional dedicated PostgreSQL database for Django tests.
DATABASE_TEST_NAME = os.getenv("DATABASE_TEST_NAME", "").strip()

if DATABASE_TEST_NAME:
    DATABASES["default"].setdefault("TEST", {})["NAME"] = DATABASE_TEST_NAME
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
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

# Private artifact storage. Local storage remains useful for development and
# single-host deployments; S3-compatible storage is recommended for multi-host
# production so web and worker processes share the same durable objects.
SDIX_PRIVATE_STORAGE_BACKEND = os.getenv(
    "SDIX_PRIVATE_STORAGE_BACKEND", "local"
).strip().lower()
if SDIX_PRIVATE_STORAGE_BACKEND not in {"local", "s3"}:
    raise RuntimeError("SDIX_PRIVATE_STORAGE_BACKEND must be either 'local' or 's3'.")

SDIX_S3_BUCKET = os.getenv("SDIX_S3_BUCKET", "").strip()
SDIX_S3_REGION = os.getenv("SDIX_S3_REGION", "").strip()
SDIX_S3_ENDPOINT_URL = os.getenv("SDIX_S3_ENDPOINT_URL", "").strip() or None
SDIX_S3_ADDRESSING_STYLE = os.getenv(
    "SDIX_S3_ADDRESSING_STYLE", "auto"
).strip().lower()
SDIX_S3_ENCRYPTION = os.getenv(
    "SDIX_S3_ENCRYPTION", "AES256"
).strip()
SDIX_S3_KMS_KEY_ID = os.getenv("SDIX_S3_KMS_KEY_ID", "").strip()

if SDIX_PRIVATE_STORAGE_BACKEND == "s3":
    validate_s3_storage_config(
        bucket=SDIX_S3_BUCKET,
        region=SDIX_S3_REGION,
        endpoint_url=SDIX_S3_ENDPOINT_URL,
        addressing_style=SDIX_S3_ADDRESSING_STYLE,
        encryption=SDIX_S3_ENCRYPTION,
        kms_key_id=SDIX_S3_KMS_KEY_ID,
        debug=DEBUG,
    )

AWS_STORAGE_BUCKET_NAME = SDIX_S3_BUCKET
AWS_S3_REGION_NAME = SDIX_S3_REGION or None
AWS_S3_ENDPOINT_URL = SDIX_S3_ENDPOINT_URL
AWS_S3_ADDRESSING_STYLE = SDIX_S3_ADDRESSING_STYLE
AWS_DEFAULT_ACL = None
AWS_QUERYSTRING_AUTH = False
AWS_S3_FILE_OVERWRITE = False
AWS_S3_CUSTOM_DOMAIN = None
AWS_S3_VERIFY = True
AWS_S3_SIGNATURE_VERSION = "s3v4"
# Bound remote-storage latency and use Botocore's standard retry policy.
# The addressing style is included here because an explicit client_config
# takes precedence over AWS_S3_ADDRESSING_STYLE in django-storages.
AWS_S3_CLIENT_CONFIG = Config(
    connect_timeout=5,
    read_timeout=60,
    retries={"mode": "standard", "total_max_attempts": 4},
    signature_version="s3v4",
    s3={"addressing_style": SDIX_S3_ADDRESSING_STYLE},
)
AWS_S3_OBJECT_PARAMETERS = {
    "ServerSideEncryption": SDIX_S3_ENCRYPTION,
}
if SDIX_S3_ENCRYPTION == "aws:kms":
    AWS_S3_OBJECT_PARAMETERS["SSEKMSKeyId"] = SDIX_S3_KMS_KEY_ID

SDIX_MAX_UPLOAD_BYTES = resolve_positive_int(
    os.getenv("SDIX_MAX_UPLOAD_BYTES", str(20 * 1024 * 1024)),
    setting_name="SDIX_MAX_UPLOAD_BYTES",
)
SDIX_MAX_JSON_BODY_BYTES = resolve_positive_int(
    os.getenv("SDIX_MAX_JSON_BODY_BYTES", str(1024 * 1024)),
    setting_name="SDIX_MAX_JSON_BODY_BYTES",
)
SDIX_MAX_JSON_NESTING_DEPTH = resolve_positive_int(
    os.getenv("SDIX_MAX_JSON_NESTING_DEPTH", "64"),
    setting_name="SDIX_MAX_JSON_NESTING_DEPTH",
)
if SDIX_MAX_JSON_NESTING_DEPTH > 256:
    raise RuntimeError("SDIX_MAX_JSON_NESTING_DEPTH cannot exceed 256.")
SDIX_MAX_REQUEST_BODY_BYTES = resolve_positive_int(
    os.getenv(
        "SDIX_MAX_REQUEST_BODY_BYTES",
        str(SDIX_MAX_UPLOAD_BYTES + 1024 * 1024),
    ),
    setting_name="SDIX_MAX_REQUEST_BODY_BYTES",
)
if SDIX_MAX_REQUEST_BODY_BYTES < SDIX_MAX_UPLOAD_BYTES:
    raise RuntimeError(
        "SDIX_MAX_REQUEST_BODY_BYTES must be at least SDIX_MAX_UPLOAD_BYTES."
    )
if SDIX_MAX_JSON_BODY_BYTES > SDIX_MAX_REQUEST_BODY_BYTES:
    raise RuntimeError(
        "SDIX_MAX_JSON_BODY_BYTES cannot exceed SDIX_MAX_REQUEST_BODY_BYTES."
    )

# Orphaned intake objects are only deleted when explicitly enabled. The default
# is dry-run reporting; retain a generous grace period for interrupted uploads.
SDIX_INTAKE_ORPHAN_CLEANUP_ENABLED = os.getenv(
    "SDIX_INTAKE_ORPHAN_CLEANUP_ENABLED", "false"
).strip().lower() in {"1", "true", "yes"}
SDIX_INTAKE_ORPHAN_GRACE_HOURS = int(
    os.getenv("SDIX_INTAKE_ORPHAN_GRACE_HOURS", "48")
)
if SDIX_INTAKE_ORPHAN_GRACE_HOURS < 24:
    raise RuntimeError("SDIX_INTAKE_ORPHAN_GRACE_HOURS cannot be shorter than 24.")

DATA_UPLOAD_MAX_MEMORY_SIZE = SDIX_MAX_REQUEST_BODY_BYTES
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
# Redis is optional only for local development; production fails closed above.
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
    "DEFAULT_PARSER_CLASSES": [
        "config.parsers.BoundedJSONParser",
        "rest_framework.parsers.FormParser",
        "rest_framework.parsers.MultiPartParser",
    ],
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
        "analytics": os.getenv("SDIX_THROTTLE_ANALYTICS_RATE", "60/min"),
    },
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticatedOrReadOnly",
        "apps.authn.permissions.APIKeyScopePermission",
    ],
}

# Analytics aggregates are live by default. A short optional cache can absorb
# repeated dashboard loads; it never caches raw records or cross-tenant data.
SDIX_ANALYTICS_CACHE_SECONDS = int(os.getenv("SDIX_ANALYTICS_CACHE_SECONDS", "0"))
if not 0 <= SDIX_ANALYTICS_CACHE_SECONDS <= 3600:
    raise RuntimeError("SDIX_ANALYTICS_CACHE_SECONDS must be between 0 and 3600.")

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

# Long-running inspection and malware scan jobs use explicit queues.
CELERY_TASK_ROUTES = {
    "sdix.inspection.execute": {"queue": "inspections"},
    "sdix.worker.healthcheck": {"queue": "inspections"},
    "sdix.inspection.recover_stale": {"queue": "inspections"},
    "sdix.inspection.dispatch_outbox": {"queue": "inspections"},
    "sdix.intake.scan_artifact": {"queue": "scanning"},
    "sdix.intake.dispatch_scan_outbox": {"queue": "inspections"},
    "sdix.intake.recover_stale_scans": {"queue": "inspections"},
    "sdix.intake.recover_upload_reservations": {"queue": "inspections"},
    "sdix.intake.reconcile_orphaned_artifacts": {"queue": "inspections"},
    "sdix.transformations.execute": {"queue": "inspections"},
    "sdix.transformations.dispatch_outbox": {"queue": "inspections"},
    "sdix.transformations.recover_stale": {"queue": "inspections"},
    "sdix.transformations.reconcile_storage": {"queue": "inspections"},
}

# Dispatch durable jobs every 15 seconds and recover expired execution leases.
CELERY_BEAT_SCHEDULE = {
    "recover-stale-inspections-every-minute": {
        "task": "sdix.inspection.recover_stale",
        "schedule": 60.0,
    },
    "dispatch-inspection-outbox-every-15-seconds": {
        "task": "sdix.inspection.dispatch_outbox",
        "schedule": 15.0,
    },
    "dispatch-intake-scan-outbox-every-15-seconds": {
        "task": "sdix.intake.dispatch_scan_outbox",
        "schedule": 15.0,
    },
    "recover-stale-intake-scans-every-minute": {
        "task": "sdix.intake.recover_stale_scans",
        "schedule": 60.0,
    },
    "recover-stale-intake-upload-reservations-every-minute": {
        "task": "sdix.intake.recover_upload_reservations",
        "schedule": 60.0,
    },
    "reconcile-orphaned-intake-artifacts-every-six-hours": {
        "task": "sdix.intake.reconcile_orphaned_artifacts",
        "schedule": 21600.0,
    },
    "dispatch-transformation-outbox-every-15-seconds": {
        "task": "sdix.transformations.dispatch_outbox",
        "schedule": 15.0,
    },
    "recover-stale-transformations-every-minute": {
        "task": "sdix.transformations.recover_stale",
        "schedule": 60.0,
    },
    "reconcile-transformation-storage-every-hour": {
        "task": "sdix.transformations.reconcile_storage",
        "schedule": 3600.0,
    },
}
