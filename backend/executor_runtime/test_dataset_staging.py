"""Tests for bounded, safe dataset staging; no sandbox or network needed."""
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path

from dataset_staging import StagingError, stage_dataset, cleanup_staging


class DatasetStagingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.source = self.base / "source"
        self.parent = self.base / "staging"
        self.source.mkdir()
        self.parent.mkdir()
        (self.source / "data.csv").write_bytes(b"a,b\n1,2\n")
        (self.source / "folder").mkdir()
        (self.source / "folder" / "notes.txt").write_text("hello", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_copy_manifest_hash_and_cleanup(self):
        result = stage_dataset(self.source, ["data.csv", "folder/notes.txt"], self.parent)
        staged = Path(result["staging_dir"])
        self.assertEqual((staged / "data.csv").read_bytes(), b"a,b\n1,2\n")
        manifest = result["manifest"]
        self.assertEqual(manifest["file_count"], 2)
        self.assertEqual(manifest["files"][0]["sha256"], hashlib.sha256(b"a,b\n1,2\n").hexdigest())
        saved = json.loads(Path(result["manifest_path"]).read_text())
        self.assertEqual(saved["manifest_sha256"], manifest["manifest_sha256"])
        self.assertEqual(staged.stat().st_mode & 0o777, 0o700)
        cleanup_staging(staged, self.parent)
        self.assertFalse(staged.exists())

    def test_rejects_traversal_absolute_and_windows_path(self):
        for path in ("../outside", "/etc/passwd", "C:\\temp\\file", "folder/../../x"):
            with self.subTest(path=path), self.assertRaises(StagingError):
                stage_dataset(self.source, [path], self.parent)

    def test_rejects_symlink_input(self):
        link = self.source / "linked"
        link.symlink_to(self.base / "outside")
        with self.assertRaises(StagingError):
            stage_dataset(self.source, ["linked"], self.parent)

    def test_rejects_size_and_count_limits(self):
        with self.assertRaises(StagingError):
            stage_dataset(self.source, ["data.csv"], self.parent, max_file_bytes=2)
        with self.assertRaises(StagingError):
            stage_dataset(self.source, ["data.csv", "folder/notes.txt"], self.parent, max_files=1)
        with self.assertRaises(StagingError):
            stage_dataset(self.source, ["data.csv"], self.parent, max_total_bytes=2)

    def test_duplicate_selection_rejected(self):
        with self.assertRaises(StagingError):
            stage_dataset(self.source, ["data.csv", "data.csv"], self.parent)

    def test_cleanup_refuses_unmanaged_path(self):
        other = self.base / "unmanaged"
        other.mkdir()
        with self.assertRaises(StagingError):
            cleanup_staging(other, self.parent)


if __name__ == "__main__":
    unittest.main()
