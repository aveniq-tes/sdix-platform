"""Tests for the fail-closed artifact review gate."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from artifact_quarantine import quarantine_artifacts
from artifact_review import inspect_quarantine, record_human_decision
from dataset_staging import StagingError


class ArtifactReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.outputs = self.base / "out"
        self.parent = self.base / "quarantine"
        self.outputs.mkdir()
        self.parent.mkdir()
        (self.outputs / "data.csv").write_text("a,b\n1,2\n", encoding="utf-8")
        self.intake = quarantine_artifacts(self.outputs, self.parent)
        self.qdir = Path(self.intake["quarantine_dir"])
        self.manifest = self.intake["manifest"]

    def tearDown(self):
        self.tmp.cleanup()

    @staticmethod
    def clean_scanner(path):
        return "clean"

    def test_requires_scanner_before_approval(self):
        report = inspect_quarantine(self.qdir, self.manifest)
        self.assertEqual(report["status"], "blocked_scanner_missing")
        with self.assertRaises(StagingError):
            record_human_decision(report, "approve", "reviewer-1", "Looks good.")

    def test_clean_scan_and_validation_allow_human_approval(self):
        report = inspect_quarantine(self.qdir, self.manifest, self.clean_scanner)
        self.assertEqual(report["status"], "eligible_for_human_review")
        decision = record_human_decision(report, "approve", "reviewer-1", "Checked results.")
        self.assertEqual(decision["status"], "approved")
        self.assertEqual(decision["reviewed_manifest_sha256"], self.manifest["manifest_sha256"])

    def test_infected_or_scanner_error_blocks_approval(self):
        for result in ("infected", "error", "unknown"):
            report = inspect_quarantine(self.qdir, self.manifest, lambda _p, value=result: value)
            self.assertEqual(report["status"], "blocked_scan")
            with self.assertRaises(StagingError):
                record_human_decision(report, "approve", "reviewer", "approve anyway")

    def test_reject_is_allowed_even_when_blocked(self):
        report = inspect_quarantine(self.qdir, self.manifest)
        result = record_human_decision(report, "reject", "reviewer", "No scanner available.")
        self.assertEqual(result["status"], "rejected")

    def test_manifest_tampering_blocks_review(self):
        changed = dict(self.manifest)
        changed["file_count"] = 900
        report = inspect_quarantine(self.qdir, changed, self.clean_scanner)
        self.assertEqual(report["status"], "blocked")
        self.assertEqual(report["integrity"], "manifest_invalid")

    def test_file_tampering_blocks_review(self):
        (self.qdir / "data.csv").write_text("changed", encoding="utf-8")
        report = inspect_quarantine(self.qdir, self.manifest, self.clean_scanner)
        self.assertEqual(report["status"], "blocked")
        self.assertEqual(report["integrity"], "file_integrity_failed")

    def test_invalid_csv_blocks_approval(self):
        (self.outputs / "broken.csv").write_text("a,b\n1,2,3\n", encoding="utf-8")
        intake = quarantine_artifacts(self.outputs, self.parent)
        report = inspect_quarantine(intake["quarantine_dir"], intake["manifest"], self.clean_scanner)
        self.assertEqual(report["status"], "blocked_validation")
        with self.assertRaises(StagingError):
            record_human_decision(report, "approve", "reviewer", "I approve.")

    def test_binary_formats_are_not_auto_validated(self):
        (self.outputs / "image.png").write_bytes(b"not actually a png")
        intake = quarantine_artifacts(self.outputs, self.parent)
        report = inspect_quarantine(intake["quarantine_dir"], intake["manifest"], self.clean_scanner)
        self.assertEqual(report["status"], "blocked_validation")

    def test_requires_reviewer_and_reason(self):
        report = inspect_quarantine(self.qdir, self.manifest, self.clean_scanner)
        with self.assertRaises(StagingError):
            record_human_decision(report, "approve", "", "ok")
        with self.assertRaises(StagingError):
            record_human_decision(report, "approve", "reviewer", "")


if __name__ == "__main__":
    unittest.main()
