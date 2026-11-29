import os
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

    def _save(self, name, content):
        # FileSystemStorage applies directory_permissions_mode to the final
        # directory, but intermediate directories created by os.makedirs
        # can inherit a broader umask. Explicitly secure every component.
        root = Path(self.location)
        target_parent = Path(self.path(name)).parent
        try:
            relative_parent = target_parent.relative_to(root)
        except ValueError as exc:
            raise ImproperlyConfigured(
                "Quarantine storage path escaped its configured root."
            ) from exc

        current = root
        current.mkdir(parents=True, exist_ok=True, mode=0o700)
        if current.is_symlink():
            raise ImproperlyConfigured("Quarantine storage root cannot be a symlink.")
        os.chmod(current, 0o700)

        for component in relative_parent.parts:
            current = current / component
            if current.is_symlink():
                raise ImproperlyConfigured(
                    "Quarantine storage directories cannot be symlinks."
                )
            current.mkdir(mode=0o700, exist_ok=True)
            os.chmod(current, 0o700)

        return super()._save(name, content)

    def url(self, name):
        raise ValueError("Quarantine objects do not have public URLs.")


quarantine_storage = QuarantineStorage()
