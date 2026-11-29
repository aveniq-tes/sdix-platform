from pathlib import Path

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.files.storage import FileSystemStorage


class QuarantineStorage(FileSystemStorage):
    """Private local quarantine storage; never exposes a public URL.

    Production deployments should replace this backend with private object
    storage configured with encryption and tenant-scoped credentials.
    """

    def __init__(self, *args, **kwargs):
        location = Path(settings.SDIX_PRIVATE_UPLOAD_ROOT)
        if location.exists() and location.is_symlink():
            raise ImproperlyConfigured(
                "SDIX_PRIVATE_UPLOAD_ROOT must not be a symbolic link."
            )

        resolved_location = location.resolve()
        static_root = Path(settings.STATIC_ROOT).resolve()
        if resolved_location == static_root or static_root in resolved_location.parents:
            raise ImproperlyConfigured(
                "Private quarantine storage must be outside STATIC_ROOT."
            )

        kwargs.setdefault("location", resolved_location)
        kwargs.setdefault("base_url", None)
        kwargs.setdefault("directory_permissions_mode", 0o700)
        kwargs.setdefault("file_permissions_mode", 0o600)
        super().__init__(*args, **kwargs)

    def url(self, name):
        raise ValueError("Quarantine objects do not have public URLs.")


quarantine_storage = QuarantineStorage()
