import hashlib
import os
import tempfile
import uuid
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.test import SimpleTestCase, override_settings

from executor_runtime.quarantine_integrity import QuarantineIntegrityError

from .promotion_storage import copy_approved_review_to_private_staging


class PrivatePromotionCopyTests(SimpleTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        base = Path(self.temp.name)
        self.root = base / "promotions"
        self.static = base / "static"
        self.quarantine = base / "quarantine"
        self.media = base / "media"
        self.data = b"sample,value\nalpha,1\n"
        self.digest = hashlib.sha256(self.data).hexdigest()
        self.promotion_id = uuid.uuid4()
        self.review_id = uuid.uuid4()
        self.organization_id = uuid.uuid4()
        self.attempt_id = uuid.uuid4()
        self.promotion = SimpleNamespace(
            pk=self.promotion_id,
            review_id=self.review_id,
            organization_id=self.organization_id,
            status="requested",
            manifest_sha256="",
            review=SimpleNamespace(
                pk=self.review_id,
                status="approved",
                inspection_report={"approval_allowed": True},
                manifest_sha256="",
                manifest_snapshot={},
            ),
        )
        self.artifact = SimpleNamespace(
            state="approved",
            checksum_sha256=self.digest,
            byte_size=len(self.data),
            dataset_version=SimpleNamespace(
                dataset=SimpleNamespace(organization_id=self.organization_id)
            ),
        )
        self.review_file = SimpleNamespace(
            review_id=self.review_id,
            relative_path="nested/source.csv",
            extension=".csv",
            size_bytes=len(self.data),
            sha256=self.digest,
            artifact=self.artifact,
        )
        snapshot = {
            "manifest_version": 1,
            "status": "review_required",
            "files": [{
                "path": "nested/source.csv",
                "extension": ".csv",
                "size_bytes": len(self.data),
                "sha256": self.digest,
            }],
            "file_count": 1,
            "total_size_bytes": len(self.data),
            "source": "sandbox_output",
        }
        canonical = json.dumps(snapshot, sort_keys=True, separators=(",", ":")).encode()
        snapshot["manifest_sha256"] = hashlib.sha256(canonical).hexdigest()
        self.promotion.manifest_sha256 = snapshot["manifest_sha256"]
        self.promotion.review.manifest_sha256 = snapshot["manifest_sha256"]
        self.promotion.review.manifest_snapshot = snapshot
        self.settings = override_settings(
            SDIX_PRIVATE_PROMOTION_ROOT=self.root,
            SDIX_PRIVATE_UPLOAD_ROOT=self.quarantine,
            SDIX_PROMOTION_MAX_TOTAL_BYTES=10000,
            SDIX_MAX_UPLOAD_BYTES=10000,
            STATIC_ROOT=self.static,
            MEDIA_ROOT=self.media,
        )
        self.settings.enable()

    def tearDown(self):
        self.settings.disable()
        self.temp.cleanup()

    def copy(self, files=None, source=None, attempt=None):
        with patch(
            "apps.artifact_reviews.promotion_storage.open_verified_artifact",
            return_value=BytesIO(source if source is not None else self.data),
        ):
            return copy_approved_review_to_private_staging(
                promotion=self.promotion,
                review_files=files or [self.review_file],
                attempt_id=attempt or self.attempt_id,
            )

    def test_copies_verified_bytes_into_private_attempt_storage(self):
        result = self.copy()
        destination = self.root / str(self.promotion_id) / str(self.attempt_id) / "nested" / "source.csv"
        self.assertEqual(destination.read_bytes(), self.data)
        self.assertEqual(os.stat(self.root).st_mode & 0o777, 0o700)
        self.assertEqual(os.stat(destination).st_mode & 0o777, 0o600)
        self.assertEqual(result["file_count"], 1)
        self.assertEqual(result["total_size_bytes"], len(self.data))
        self.assertEqual(result["files"][0]["sha256"], self.digest)
        self.assertNotIn("absolute_path", result)
        self.assertNotIn("storage_path", result)

    def test_repeated_attempt_does_not_overwrite_existing_copy(self):
        self.copy()
        with self.assertRaises(FileExistsError):
            self.copy()

    def test_tampered_source_bytes_do_not_publish_final_file(self):
        with self.assertRaises(QuarantineIntegrityError):
            self.copy(source=b"changed bytes")
        directory = self.root / str(self.promotion_id) / str(self.attempt_id) / "nested"
        self.assertFalse((directory / "source.csv").exists())
        self.assertEqual(list(directory.glob("*.partial")) + list(directory.glob(".promotion-*.partial")), [])

    def test_rejects_traversal_paths(self):
        malicious = SimpleNamespace(
            relative_path="../escape.csv",
            size_bytes=len(self.data),
            sha256=self.digest,
            artifact=self.artifact,
        )
        with self.assertRaises(ValidationError):
            self.copy(files=[malicious])

    def test_rejects_backslash_and_unapproved_extension(self):
        for name in ("nested\\escape.csv", "data.py", "/absolute/data.csv", "bad:name.csv", "trailing .csv"):
            malicious = SimpleNamespace(
                relative_path=name,
                size_bytes=len(self.data),
                sha256=self.digest,
                artifact=self.artifact,
            )
            with self.assertRaises(ValidationError):
                self.copy(files=[malicious])

    def test_rejects_staging_root_inside_quarantine_or_static(self):
        for invalid_root in (self.quarantine / "nested", self.static / "promotions"):
            with override_settings(SDIX_PRIVATE_PROMOTION_ROOT=invalid_root):
                with self.assertRaises(ImproperlyConfigured):
                    self.copy()

    def test_symlink_destination_component_is_blocked(self):
        self.root.mkdir(mode=0o700)
        promotion_dir = self.root / str(self.promotion_id)
        promotion_dir.mkdir(mode=0o700)
        attempt_dir = promotion_dir / str(self.attempt_id)
        attempt_dir.mkdir(mode=0o700)
        outside = Path(self.temp.name) / "outside"
        outside.mkdir()
        (attempt_dir / "nested").symlink_to(outside, target_is_directory=True)
        with self.assertRaises(OSError):
            self.copy()
        self.assertFalse((outside / "source.csv").exists())

    def test_rejects_mismatched_source_metadata_before_copy(self):
        bad = SimpleNamespace(
            relative_path="data.csv",
            size_bytes=len(self.data),
            sha256="0" * 64,
            artifact=self.artifact,
        )
        with self.assertRaises(QuarantineIntegrityError):
            self.copy(files=[bad])

    def test_total_size_limit_fails_closed(self):
        with override_settings(SDIX_PROMOTION_MAX_TOTAL_BYTES=2):
            with self.assertRaises(ValidationError):
                self.copy()


    def test_blank_media_root_is_not_treated_as_public_storage(self):
        with override_settings(MEDIA_ROOT=""):
            result = self.copy(attempt=uuid.uuid4())
        self.assertEqual(result["file_count"], 1)


    def test_symlink_promotion_root_is_rejected(self):
        real = Path(self.temp.name) / "real-root"
        real.mkdir()
        link = Path(self.temp.name) / "root-link"
        link.symlink_to(real, target_is_directory=True)
        with override_settings(SDIX_PRIVATE_PROMOTION_ROOT=link):
            with self.assertRaises(ImproperlyConfigured):
                self.copy()


    def test_incomplete_file_set_is_rejected(self):
        extra = SimpleNamespace(
            review_id=self.review_id,
            relative_path="missing.csv",
            size_bytes=1,
            sha256="a" * 64,
            extension=".csv",
            artifact=self.artifact,
        )
        with self.assertRaises(QuarantineIntegrityError):
            self.copy(files=[self.review_file, extra])

    def test_promotion_digest_must_match_manifest_snapshot(self):
        self.promotion.manifest_sha256 = "0" * 64
        with self.assertRaises(QuarantineIntegrityError):
            self.copy()


    def test_rejects_artifact_from_another_tenant(self):
        self.artifact.dataset_version.dataset.organization_id = uuid.uuid4()
        with self.assertRaises(ValidationError):
            self.copy()


    def test_shared_system_directory_cannot_be_private_root(self):
        with override_settings(SDIX_PRIVATE_PROMOTION_ROOT="/tmp"):
            with self.assertRaises(ImproperlyConfigured):
                self.copy()
