import os
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.files.storage import FileSystemStorage
from storages.backends.s3 import S3Storage


class QuarantineStorage(FileSystemStorage):
    """Private local quarantine storage for development and single-host setups.

    Multi-instance deployments must use shared durable storage or the S3 backend.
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


class PrivateS3Storage(S3Storage):
    """S3-compatible private object storage; public URL generation is disabled."""

    def __init__(self, *args, **kwargs):
        if not settings.AWS_STORAGE_BUCKET_NAME:
            raise ImproperlyConfigured(
                "SDIX_S3_BUCKET is required when S3 private storage is selected."
            )
        # These options are security invariants for SDIX private objects,
        # not caller-configurable defaults.
        kwargs["default_acl"] = None
        kwargs["querystring_auth"] = False
        kwargs["file_overwrite"] = False
        kwargs["custom_domain"] = None
        super().__init__(*args, **kwargs)

    def get_object_parameters(self, name):
        # Never allow a global or per-instance object parameter to attach a
        # public ACL to private SDIX artifacts.
        parameters = super().get_object_parameters(name)
        for acl_parameter in (
            "ACL",
            "GrantFullControl",
            "GrantRead",
            "GrantReadACP",
            "GrantWrite",
            "GrantWriteACP",
        ):
            parameters.pop(acl_parameter, None)
        parameters["ServerSideEncryption"] = settings.SDIX_S3_ENCRYPTION
        if settings.SDIX_S3_ENCRYPTION == "aws:kms":
            parameters["SSEKMSKeyId"] = settings.SDIX_S3_KMS_KEY_ID
        else:
            parameters.pop("SSEKMSKeyId", None)
        return parameters

    def url(self, name):
        raise ValueError("Quarantine objects do not have public URLs.")


if settings.SDIX_PRIVATE_STORAGE_BACKEND == "s3":
    quarantine_storage = PrivateS3Storage()
else:
    quarantine_storage = QuarantineStorage()
