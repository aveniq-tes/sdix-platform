import csv
import hashlib
import io
import json
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from apps.intake.models import Artifact
from .inspectors import (
    InspectionError,
    _CsvWidthScanner,
    _finding,
    _profile,
    inspect_artifact,
)


class MemoryFile:
    name = "private-storage-key"

    def __init__(self, content):
        self.content = content

    def open(self, mode):
        return io.BytesIO(self.content)


class CsvInspectorTests(SimpleTestCase):
    def inspect_content(self, content):
        artifact = SimpleNamespace(
            state=Artifact.State.CLEAN,
            byte_size=len(content),
            checksum_sha256=hashlib.sha256(content).hexdigest(),
            detected_format="csv",
            file=MemoryFile(content),
        )
        return inspect_artifact(artifact)

    def assert_inspection_error(self, content, expected_code, sensitive_value=None):
        with self.assertRaises(InspectionError) as raised:
            self.inspect_content(content)

        self.assertEqual(str(raised.exception), expected_code)
        if sensitive_value is not None:
            self.assertNotIn(sensitive_value, str(raised.exception))

    def test_csv_profile_matches_materialized_reference_and_accepts_short_rows(self):
        content = (
            "\ufeffname,email,phone,score\n"
            '"Alice, Jr.",alice@example.test,+12025550123,1\n'
            "Bob,,+12025550124,1\n"
            "Bob,,+12025550124,1\n"
            "Carol,carol@example.test,+12025550125,1000\n"
            "Short\n"
        ).encode("utf-8")
        parsed = list(csv.reader(io.StringIO(content.decode("utf-8-sig")), strict=True))
        columns, rows = parsed[0], parsed[1:]
        unique_rows = {
            json.dumps(row, sort_keys=True, ensure_ascii=False, default=str)
            for row in rows
        }
        duplicate_count = len(rows) - len(unique_rows)
        expected_summary, expected_findings = _profile(
            columns, rows, duplicate_count, "csv"
        )
        expected_summary.update(
            {
                "verified_sha256": hashlib.sha256(content).hexdigest(),
                "verified_byte_size": len(content),
                "verified_storage_key": MemoryFile.name,
            }
        )
        if duplicate_count:
            expected_findings.append(
                _finding(
                    "quality.duplicate_rows",
                    "data_quality",
                    "medium",
                    "Duplicate rows detected",
                    f"{duplicate_count} records are exact duplicates.",
                    "Review whether duplicates are expected or indicate repeated collection.",
                    {"duplicate_count": duplicate_count},
                )
            )

        summary, findings = self.inspect_content(content)

        self.assertEqual(summary, expected_summary)
        self.assertEqual(findings, expected_findings)
        self.assertEqual(summary["missing_value_count"], 5)

    def test_numeric_profile_cap_counts_numeric_columns_not_column_positions(self):
        columns = [f"field_{index}" for index in range(31)]
        rows = [
            ["text"] * 5 + [str(row_index)] * 26
            for row_index in range(4)
        ]
        content = (
            ",".join(columns)
            + "\n"
            + "\n".join(",".join(row) for row in rows)
            + "\n"
        ).encode("utf-8")
        expected_summary, expected_findings = _profile(
            columns, rows, 0, "csv"
        )
        expected_summary.update(
            {
                "verified_sha256": hashlib.sha256(content).hexdigest(),
                "verified_byte_size": len(content),
                "verified_storage_key": MemoryFile.name,
            }
        )

        summary, findings = self.inspect_content(content)

        self.assertEqual(summary, expected_summary)
        self.assertEqual(findings, expected_findings)
        self.assertEqual(
            list(summary["numeric_summary"]),
            [f"field_{index}" for index in range(5, 30)],
        )

    def test_csv_header_over_column_limit_is_rejected_without_raw_content(self):
        content = (
            (",".join(f"column-{index}" for index in range(101)) + "\n")
            .encode("utf-8")
        )

        self.assert_inspection_error(content, "column_limit_exceeded")

    def test_csv_row_over_column_limit_is_rejected_without_raw_content(self):
        sensitive_value = "private-cell-value"
        cells = [sensitive_value] + ["x"] * 100
        content = ("header\n" + ",".join(cells) + "\n").encode("utf-8")

        self.assert_inspection_error(
            content, "column_limit_exceeded", sensitive_value
        )

    def test_extremely_wide_csv_row_is_rejected_before_csv_reader_allocates_it(self):
        content = b"header\n" + b"," * 1_000_000

        with patch("apps.inspection.inspectors.csv.reader") as csv_reader:
            self.assert_inspection_error(content, "column_limit_exceeded")

        csv_reader.assert_not_called()

    def test_csv_width_scanner_handles_split_bom_and_escaped_quotes(self):
        scanner = _CsvWidthScanner()

        for chunk in (
            b"\xef",
            b"\xbb",
            b'\xbf"quoted, "',
            b'"comma"',
            b'"",next\r',
            b"\n",
        ):
            scanner.feed(chunk)

        self.assertFalse(scanner.too_wide)

    def test_csv_row_wider_than_header_is_rejected_without_raw_content(self):
        sensitive_value = "private-extra-column"
        content = f"left,right\n1,2,{sensitive_value}\n".encode("utf-8")

        self.assert_inspection_error(
            content, "csv_row_width_mismatch", sensitive_value
        )

    def test_csv_malformed_quoting_uses_generic_parse_error(self):
        sensitive_value = "private-unclosed-field"
        content = f"name\n\"{sensitive_value}".encode("utf-8")

        self.assert_inspection_error(
            content, "csv_parse_error", sensitive_value
        )

    def test_csv_invalid_utf8_uses_existing_error_code(self):
        self.assert_inspection_error(b"name\n\xff\n", "invalid_utf8")

    def test_invalid_utf8_error_precedes_csv_width_error(self):
        content = b"header\n" + b"," * 1_000 + b"\xff"

        self.assert_inspection_error(content, "invalid_utf8")

    def test_csv_row_limit_remains_enforced(self):
        with patch("apps.inspection.inspectors.MAX_ROWS", 1):
            self.assert_inspection_error(
                b"name\nfirst\nsecond\n", "record_limit_exceeded"
            )

    def test_csv_file_size_limit_remains_enforced(self):
        with patch("apps.inspection.inspectors.MAX_BYTES", 5):
            self.assert_inspection_error(
                b"name!\n", "inspection_size_limit_exceeded"
            )