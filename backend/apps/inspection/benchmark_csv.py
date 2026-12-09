"""Reproducible, in-memory benchmark for CSV inspection computation.

Run with the project's configured interpreter:
    python backend/apps/inspection/benchmark_csv.py --runs 5

The harness uses deterministic generated CSV and an in-memory file object. It
does not upload files, access Django's database, contact object storage, or run
malware scanning. Peak RSS is sampled only during each inspection invocation.
"""

import argparse
import csv
import gc
import hashlib
import hmac
import io
import json
import math
import os
import platform
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace


BACKEND_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND_DIR))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django

django.setup()

from apps.inspection.inspectors import (  # noqa: E402
    MAX_BYTES,
    MAX_COLUMNS,
    MAX_ROWS,
    InspectionError,
    _finding,
    _profile,
    inspect_artifact,
)
from apps.intake.models import Artifact  # noqa: E402


CASE_NAMES = (
    "typical_small",
    "large_row_count",
    "large_column_count",
    "long_field_values",
    "duplicate_heavy",
    "missing_value_heavy",
    "malformed_csv",
    "near_size_limit",
)


class MemoryFile:
    name = "benchmark-memory.csv"

    def __init__(self, content):
        self.content = content

    def open(self, mode):
        return io.BytesIO(self.content)


def make_csv(case_name):
    cases = {
        "typical_small": (1_200, 10, 90),
        "large_row_count": (25_000, 10, 3),
        "large_column_count": (25_000, 100, 1),
        "long_field_values": (4_500, 5, 500),
        "duplicate_heavy": (25_000, 10, 8),
        "missing_value_heavy": (25_000, 20, 3),
        "near_size_limit": (25_000, 10, 88),
    }
    if case_name == "malformed_csv":
        return b"name,value\n\"unterminated,private\n"

    row_count, column_count, value_length = cases[case_name]
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow([f"column_{index}" for index in range(column_count)])
    filler = "x" * value_length
    for row_index in range(row_count):
        if case_name == "duplicate_heavy":
            row = [f"record-{row_index % 100}"] + [filler] * (column_count - 1)
        elif case_name == "missing_value_heavy":
            row = [
                "" if (row_index + column_index) % 5 else str(row_index)
                for column_index in range(column_count)
            ]
        else:
            row = [str(row_index)] + [filler] * (column_count - 1)
        writer.writerow(row)
    content = output.getvalue().encode("utf-8")
    if len(content) > MAX_BYTES:
        raise ValueError(f"Generated {case_name} exceeds the {MAX_BYTES}-byte cap.")
    return content


def make_artifact(content):
    return SimpleNamespace(
        state=Artifact.State.CLEAN,
        byte_size=len(content),
        checksum_sha256=hashlib.sha256(content).hexdigest(),
        detected_format="csv",
        file=MemoryFile(content),
    )


def materialized_reference(artifact):
    """Previous materialized CSV algorithm, retained only as a parity baseline."""
    with artifact.file.open("rb") as raw:
        content = raw.read(MAX_BYTES + 1)
    if len(content) != artifact.byte_size:
        raise InspectionError("artifact_size_mismatch")
    digest = hashlib.sha256(content).hexdigest()
    if not hmac.compare_digest(digest, artifact.checksum_sha256.lower()):
        raise InspectionError("artifact_checksum_mismatch")
    if len(content) > MAX_BYTES:
        raise InspectionError("inspection_size_limit_exceeded")
    text = content.decode("utf-8-sig")
    try:
        reader = csv.reader(io.StringIO(text), strict=True)
        columns = next(reader, None)
        if columns is None:
            raise InspectionError("empty_csv")
        rows = []
        for row in reader:
            if len(rows) >= MAX_ROWS:
                raise InspectionError("record_limit_exceeded")
            rows.append(row)
    except UnicodeDecodeError:
        raise InspectionError("invalid_utf8") from None
    except csv.Error:
        raise InspectionError("csv_parse_error") from None

    if len(columns) > MAX_COLUMNS:
        raise InspectionError("column_limit_exceeded")
    seen = set()
    duplicates = 0
    for row in rows:
        key = json.dumps(row, sort_keys=True, ensure_ascii=False, default=str)
        if key in seen:
            duplicates += 1
        else:
            seen.add(key)
    summary, findings = _profile(columns, rows, duplicates, "csv")
    summary["verified_sha256"] = digest
    summary["verified_byte_size"] = len(content)
    summary["verified_storage_key"] = MemoryFile.name
    if duplicates:
        findings.append(
            _finding(
                "quality.duplicate_rows",
                "data_quality",
                "medium",
                "Duplicate rows detected",
                f"{duplicates} records are exact duplicates.",
                "Review whether duplicates are expected or indicate repeated collection.",
                {"duplicate_count": duplicates},
            )
        )
    if not rows:
        findings.append(
            _finding(
                "quality.empty_dataset",
                "data_quality",
                "high",
                "No records found",
                "The dataset contains headers but no data records.",
                "Confirm the dataset export or collection completed.",
            )
        )
    return summary, findings[:250]


def run_inspector(mode, content, artifact=None):
    artifact = artifact or make_artifact(content)
    try:
        if mode == "materialized_reference":
            summary, findings = materialized_reference(artifact)
        else:
            summary, findings = inspect_artifact(artifact)
        return {"summary": summary, "findings": findings}
    except InspectionError as error:
        return {"error_code": str(error)}


def current_rss_bytes():
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        class ProcessMemoryCounters(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
                ("PrivateUsage", ctypes.c_size_t),
            ]

        process = ctypes.WinDLL("kernel32", use_last_error=True).GetCurrentProcess
        process.restype = wintypes.HANDLE
        counters = ProcessMemoryCounters()
        counters.cb = ctypes.sizeof(counters)
        get_memory = ctypes.WinDLL("psapi", use_last_error=True).GetProcessMemoryInfo
        get_memory.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(ProcessMemoryCounters),
            wintypes.DWORD,
        ]
        if not get_memory(process(), ctypes.byref(counters), counters.cb):
            raise ctypes.WinError(ctypes.get_last_error())
        return counters.WorkingSetSize

    statm = Path("/proc/self/statm")
    if statm.exists():
        resident_pages = int(statm.read_text(encoding="ascii").split()[1])
        return resident_pages * os.sysconf("SC_PAGE_SIZE")

    try:
        import resource

        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return int(peak if sys.platform == "darwin" else peak * 1024)
    except (ImportError, OSError, ValueError):
        return None


class RssSampler:
    def __init__(self):
        self.baseline = current_rss_bytes()
        self.peak = self.baseline
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self.sample, daemon=True)

    def sample(self):
        while not self.stop_event.wait(0.005):
            current = current_rss_bytes()
            if current is not None:
                self.peak = max(self.peak or 0, current)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.stop_event.set()
        self.thread.join()
        current = current_rss_bytes()
        if current is not None:
            self.peak = max(self.peak or 0, current)


def benchmark_worker(case_name, mode, runs):
    content = make_csv(case_name)
    artifact = make_artifact(content)
    expected_error = "csv_parse_error" if case_name == "malformed_csv" else None
    wall_samples = []
    cpu_samples = []
    peak_rss = None
    incremental_peak_rss = None

    for _ in range(runs):
        gc.collect()
        with RssSampler() as sampler:
            wall_started = time.perf_counter()
            cpu_started = time.process_time_ns()
            result = run_inspector(mode, content, artifact)
            cpu_samples.append((time.process_time_ns() - cpu_started) / 1_000_000_000)
            wall_samples.append(time.perf_counter() - wall_started)
        if result.get("error_code") != expected_error:
            raise RuntimeError(f"Unexpected {mode} result for benchmark case {case_name}.")
        if sampler.peak is not None:
            peak_rss = max(peak_rss or 0, sampler.peak)
            if sampler.baseline is not None:
                incremental_peak_rss = max(
                    incremental_peak_rss or 0,
                    sampler.peak - sampler.baseline,
                )

    median_wall = statistics.median(wall_samples)
    return {
        "median_wall_seconds": median_wall,
        "median_cpu_seconds": statistics.median(cpu_samples),
        "p95_wall_seconds": (
            sorted(wall_samples)[math.ceil(0.95 * runs) - 1]
            if runs >= 20
            else None
        ),
        "runs": runs,
        "throughput_mib_per_second": (
            len(content) / (1024 * 1024) / median_wall
            if median_wall and expected_error is None
            else None
        ),
        "sampled_peak_rss_mib": (
            round(peak_rss / (1024 * 1024), 2) if peak_rss is not None else None
        ),
        "sampled_peak_rss_delta_mib": (
            round(incremental_peak_rss / (1024 * 1024), 2)
            if incremental_peak_rss is not None
            else None
        ),
        "expected_error": expected_error,
    }


def run_case(case_name, runs):
    content = make_csv(case_name)
    artifact = make_artifact(content)
    reference = run_inspector("materialized_reference", content, artifact)
    optimized = run_inspector("optimized", content, artifact)
    equivalent = reference == optimized
    if not equivalent:
        raise RuntimeError(f"Output/error equivalence failed for case {case_name}.")
    expected_error = "csv_parse_error" if case_name == "malformed_csv" else None
    if optimized.get("error_code") != expected_error:
        raise RuntimeError(f"Unexpected failure behavior for case {case_name}.")

    results = {}
    for mode in ("materialized_reference", "optimized"):
        completed = subprocess.run(
            [
                sys.executable,
                str(Path(__file__).resolve()),
                "--worker",
                case_name,
                mode,
                str(runs),
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        results[mode] = json.loads(completed.stdout)

    return {
        "case": case_name,
        "input_bytes": len(content),
        "output_and_failure_equivalent": equivalent,
        "expected_error": expected_error,
        "materialized_reference": results["materialized_reference"],
        "optimized": results["optimized"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--case", choices=CASE_NAMES, action="append")
    parser.add_argument("--compact", action="store_true")
    parser.add_argument("--worker", nargs=3, metavar=("CASE", "MODE", "RUNS"))
    arguments = parser.parse_args()
    if arguments.runs < 1:
        parser.error("--runs must be positive")

    if arguments.worker:
        case_name, mode, runs_text = arguments.worker
        print(json.dumps(benchmark_worker(case_name, mode, int(runs_text))))
        return

    cases = [run_case(case_name, arguments.runs) for case_name in (arguments.case or CASE_NAMES)]
    if arguments.compact:
        cases = [
            {
                "case": case["case"],
                "input_bytes": case["input_bytes"],
                "output_and_failure_equivalent": case["output_and_failure_equivalent"],
                "expected_error": case["expected_error"],
                "materialized_reference": {
                    key: case["materialized_reference"][key]
                    for key in (
                        "median_wall_seconds",
                        "median_cpu_seconds",
                        "p95_wall_seconds",
                        "throughput_mib_per_second",
                        "sampled_peak_rss_mib",
                        "sampled_peak_rss_delta_mib",
                    )
                },
                "optimized": {
                    key: case["optimized"][key]
                    for key in (
                        "median_wall_seconds",
                        "median_cpu_seconds",
                        "p95_wall_seconds",
                        "throughput_mib_per_second",
                        "sampled_peak_rss_mib",
                        "sampled_peak_rss_delta_mib",
                    )
                },
            }
            for case in cases
        ]
    report = {
        "method": "in-memory deterministic CSV; excludes upload/storage provider, database, network, and malware scanning",
        "rss_method": "sampled process working-set/RSS every 5 ms during each inspector invocation; includes interpreter and resident fixture",
        "p95_method": "nearest-rank p95 reported only with at least 20 timed runs",
        "python": platform.python_version(),
        "platform": platform.platform(),
        "cases": cases,
    }
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()