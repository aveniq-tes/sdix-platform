import os
import tempfile
import uuid
from pathlib import Path
from types import SimpleNamespace

from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.files.base import ContentFile
from django.test import SimpleTestCase, override_settings

from .models import artifact_upload_to
from .storage import QuarantineStorage


class ArtifactUploadKeyTests(SimpleTestCase):
    def test_key_uses_tenant_dataset_version_and_artifact_identity(self):
        artifact_id = uuid.uuid4()
        dataset = SimpleNamespace(organization_id=17)
        version = SimpleNamespace(dataset=dataset, dataset_id=23, pk=31)
        artifact = SimpleNamespace(
            dataset_version=version,
            dataset_version_id=31,
            pk=artifact_id,
        )

        key = artifact_upload_to(artifact, "../../customer-secret-name.CSV")

        self.assertEqual(
            key,
            f"organizations/17/datasets/23/versions/31/{artifact_id.hex}.csv",
        )
        self.assertNotIn("customer-secret-name", key)
        self.assertNotIn("..", key)

    def test_key_rejects_unapproved_extensions(self):
        artifact = SimpleNamespace()
        with self.assertRaises(ValidationError):
            artifact_upload_to(artifact, "payload.py")


class QuarantineStorageTests(SimpleTestCase):
    def make_storage(self, root, static_root):
        return override_settings(
            SDIX_PRIVATE_UPLOAD_ROOT=str(root),
            STATIC_ROOT=str(static_root),
        )

    def test_nested_storage_is_private_and_has_no_public_url(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "private"
            static_root = Path(directory) / "static"
            with self.make_storage(root, static_root):
                storage = QuarantineStorage()
                name = "organizations/17/datasets/23/versions/31/object.csv"
                saved_name = storage._save(name, ContentFile(b"private data"))
                stored_path = Path(storage.path(saved_name))

                self.assertTrue(stored_path.is_file())
                self.assertEqual(os.stat(root).st_mode & 0o777, 0o700)
                self.assertEqual(os.stat(root / "organizations").st_mode & 0o777, 0o700)
                self.assertEqual(os.stat(stored_path).st_mode & 0o777, 0o600)
                with self.assertRaises(ValueError):
                    storage.url(saved_name)

    def test_storage_root_inside_static_root_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            static_root = Path(directory) / "static"
            root = static_root / "private"
            with self.make_storage(root, static_root):
                with self.assertRaises(ImproperlyConfigured):
                    QuarantineStorage()

    def test_symlink_storage_root_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            real_root = base / "real-private"
            real_root.mkdir()
            link_root = base / "private-link"
            link_root.symlink_to(real_root, target_is_directory=True)
            with self.make_storage(link_root, base / "static"):
                with self.assertRaises(ImproperlyConfigured):
                    QuarantineStorage()
