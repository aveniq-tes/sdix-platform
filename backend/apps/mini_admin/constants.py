import hashlib

from django.conf import settings


MINI_ADMIN_ACCESS_GROUP = "Mini Admin Access"
MINI_ADMIN_MANAGER_GROUP = "Mini Admin Manager"
FULL_DJANGO_ADMIN_GROUP = "Full Django Admin Access"

MINI_ADMIN_GROUPS = (
    MINI_ADMIN_ACCESS_GROUP,
    MINI_ADMIN_MANAGER_GROUP,
    FULL_DJANGO_ADMIN_GROUP,
)

MINI_ADMIN_COOKIE_PATH = f"/{settings.MINI_ADMIN_PATH}/"
LEGACY_MINI_ADMIN_COOKIE_NAME = "sdix_mini_admin"
LEGACY_MINI_ADMIN_OAUTH_COOKIE_NAME = "sdix_mini_admin_oauth"


def _path_cookie_name(prefix, path):
    digest = hashlib.sha256(path.encode("utf-8")).hexdigest()[:12]
    return f"{prefix}_{digest}"


MINI_ADMIN_COOKIE_BINDINGS = (
    (
        _path_cookie_name("sdix_mini_admin", MINI_ADMIN_COOKIE_PATH),
        MINI_ADMIN_COOKIE_PATH,
    ),
)
if settings.MINI_ADMIN_PREVIOUS_PATH:
    _previous_cookie_path = f"/{settings.MINI_ADMIN_PREVIOUS_PATH}/"
    _previous_cookie_name = (
        LEGACY_MINI_ADMIN_COOKIE_NAME
        if settings.MINI_ADMIN_PREVIOUS_PATH.lower() == "mini-admin"
        else _path_cookie_name("sdix_mini_admin", _previous_cookie_path)
    )
    MINI_ADMIN_COOKIE_BINDINGS += ((_previous_cookie_name, _previous_cookie_path),)

MINI_ADMIN_COOKIE_NAME = MINI_ADMIN_COOKIE_BINDINGS[0][0]
MINI_ADMIN_COOKIE_PATHS = tuple(path for _, path in MINI_ADMIN_COOKIE_BINDINGS)

MINI_ADMIN_OAUTH_COOKIE_BINDINGS = tuple(
    (
        _path_cookie_name("sdix_mini_admin_oauth", path),
        f"{path}auth/google/",
    )
    for path in (MINI_ADMIN_COOKIE_PATH,)
)
if settings.MINI_ADMIN_PREVIOUS_PATH:
    _previous_oauth_cookie_name = (
        LEGACY_MINI_ADMIN_OAUTH_COOKIE_NAME
        if settings.MINI_ADMIN_PREVIOUS_PATH.lower() == "mini-admin"
        else _path_cookie_name("sdix_mini_admin_oauth", _previous_cookie_path)
    )
    MINI_ADMIN_OAUTH_COOKIE_BINDINGS += (
        (_previous_oauth_cookie_name, f"{_previous_cookie_path}auth/google/"),
    )
MINI_ADMIN_COOKIE_SALT = "apps.mini_admin.auth.v1"
