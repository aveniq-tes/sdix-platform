"""Quarantine intake tests; never execute or extract artifacts."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from artifact_quarantine import quarantine_artifacts, cleanup_quarantine
from dataset_staging import StagingError


class ArtifactQuarantineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.outputs = self.base / "outputs"
        self.parent = self.base / "quarantine"
        self.outputs.mkdir()
        self.parent.mkdir()
        (self.outputs / "result.csv").write_text("x,y\n1,2\n", encoding="utf-8")
        (self.outputs / "summary").mkdir()
        (self.outputs / "summary" / "notes.txt").write_text("result summary", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_quarantines_files_and_marks_review_required(self):
        result = quarantine_artifacts(self.outputs, self.parent)
        dest = Path(result["quarantine_dir"])
        self.assertEqual((dest / "result.csv").read_text(), "x,y\n1,2\n")
        manifest = result["manifest"]
        self.assertEqual(manifest["status"], "review_required")
        self.assertEqual(manifest["file_count"], 2)
        self.assertEqual(manifest["files"][0]["sha256"], hashlib.sha256(b"x,y\n1,2\n").hexdigest())
        saved = json.loads(Path(result["manifest_path"]).read_text())
        self.assertEqual(saved["manifest_sha256"], manifest["manifest_sha256"])
        self.assertEqual(dest.stat().st_mode & 0o777, 0o700)
        cleanup_quarantine(dest, self.parent)
        self.assertFalse(dest.exists())

    def test_rejects_executable_and_archive_types(self):
        for ext in (".py", ".exe", ".zip", ".tar.gz"):
            isolated = self.base / ("out-" + ext.replace(".", "_"))
            isolated.mkdir()
            (isolated / ("unsafe" + ext)).write_bytes(b"unsafe")
            with self.subTest(ext=ext), self.assertRaises(StagingError):
                quarantine_artifacts(isolated, self.parent)

    def test_rejects_symlinks(self):
        (self.outputs / "link.txt").symlink_to(self.base / "outside")
        with self.assertRaises(StagingError):
            quarantine_artifacts(self.outputs, self.parent)

    def test_enforces_file_and_byte_limits(self):
        with self.assertRaises(StagingError):
            quarantine_artifacts(self.outputs, self.parent, max_files=1)
        with self.assertRaises(StagingError):
            quarantine_artifacts(self.outputs, self.parent, max_file_bytes=2)
        with self.assertRaises(StagingError):
            quarantine_artifacts(self.outputs, self.parent, max_total_bytes=2)

    def test_no_outputs_fails(self):
        empty = self.base / "empty"
        empty.mkdir()
        with self.assertRaises(StagingError):
            quarantine_artifacts(empty, self.parent)

    def test_cleanup_rejects_unmanaged_directory(self):
        other = self.base / "outside"
        other.mkdir()
        with self.assertRaises(StagingError):
            cleanup_quarantine(other, self.parent)


if __name__ == "__main__":
    unittest.main()
