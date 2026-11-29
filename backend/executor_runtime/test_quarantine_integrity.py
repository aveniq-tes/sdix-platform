import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path

from quarantine_integrity import QuarantineIntegrityError, verify_quarantine_directory


def manifest_for(files):
    value = {
        "manifest_version": 1,
        "status": "review_required",
        "files": files,
        "file_count": len(files),
        "total_size_bytes": sum(item["size_bytes"] for item in files),
        "source": "sandbox_output",
    }
    payload = json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")
    value["manifest_sha256"] = hashlib.sha256(payload).hexdigest()
    return value


class QuarantineIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "quarantine"
        self.root.mkdir()
        (self.root / "nested").mkdir()
        (self.root / "data.csv").write_bytes(b"a,b\n1,2\n")
        (self.root / "nested" / "notes.txt").write_bytes(b"checked")
        self.manifest = manifest_for([
            {"path": "data.csv", "extension": ".csv", "size_bytes": 8,
             "sha256": hashlib.sha256(b"a,b\n1,2\n").hexdigest()},
            {"path": "nested/notes.txt", "extension": ".txt", "size_bytes": 7,
             "sha256": hashlib.sha256(b"checked").hexdigest()},
        ])

    def tearDown(self):
        self.tmp.cleanup()

    def test_verifies_actual_bytes_and_returns_receipt(self):
        result = verify_quarantine_directory(self.root, self.manifest)
        self.assertEqual(result["status"], "verified")
        self.assertEqual(result["file_count"], 2)
        self.assertEqual(result["total_size_bytes"], 15)
        self.assertEqual(result["manifest_sha256"], self.manifest["manifest_sha256"])

    def test_detects_modified_bytes(self):
        (self.root / "data.csv").write_bytes(b"tampered")
        with self.assertRaises(QuarantineIntegrityError):
            verify_quarantine_directory(self.root, self.manifest)

    def test_detects_missing_file(self):
        (self.root / "data.csv").unlink()
        with self.assertRaises(QuarantineIntegrityError):
            verify_quarantine_directory(self.root, self.manifest)

    def test_rejects_symlink_file(self):
        (self.root / "data.csv").unlink()
        outside = Path(self.tmp.name) / "outside.csv"
        outside.write_bytes(b"a,b\n1,2\n")
        (self.root / "data.csv").symlink_to(outside)
        with self.assertRaises(QuarantineIntegrityError):
            verify_quarantine_directory(self.root, self.manifest)

    def test_rejects_symlink_directory(self):
        nested = self.root / "nested"
        nested.rename(self.root / "real-nested")
        (self.root / "nested").symlink_to(self.root / "real-nested", target_is_directory=True)
        with self.assertRaises(QuarantineIntegrityError):
            verify_quarantine_directory(self.root, self.manifest)

    def test_rejects_path_traversal_and_windows_paths(self):
        for path in ("../outside.csv", "C:/outside.csv", "nested\\..\\outside.csv", "/tmp/outside.csv"):
            bad = manifest_for([{"path": path, "extension": ".csv", "size_bytes": 1,
                                 "sha256": "a" * 64}])
            with self.subTest(path=path), self.assertRaises(QuarantineIntegrityError):
                verify_quarantine_directory(self.root, bad)

    def test_rejects_manifest_tampering(self):
        bad = dict(self.manifest)
        bad["total_size_bytes"] += 1
        with self.assertRaises(QuarantineIntegrityError):
            verify_quarantine_directory(self.root, bad)

    def test_rejects_hard_linked_file(self):
        original = self.root / "data.csv"
        linked = self.root / "linked.csv"
        os.link(original, linked)
        bad = manifest_for([{"path": "linked.csv", "extension": ".csv", "size_bytes": 8,
                             "sha256": hashlib.sha256(b"a,b\n1,2\n").hexdigest()}])
        with self.assertRaises(QuarantineIntegrityError):
            verify_quarantine_directory(self.root, bad)


if __name__ == "__main__":
    unittest.main()
