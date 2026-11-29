"""Opt-in sandbox smoke test: runs a fixed, harmless command in gVisor.

Never accepts a user-supplied command. Requires a preloaded image pinned by digest.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys

IMAGE_RE = re.compile(r"^.+@sha256:[0-9a-f]{64}$")
FIXED_TEST = (
    "set -eu; "
    "printf 'SDIX_SANDBOX_SMOKE_OK\\n'; "
    "if touch /sdix-root-write-probe 2>/dev/null; then "
    "echo 'root filesystem unexpectedly writable' >&2; exit 20; fi; "
    "touch /tmp/sdix-scratch-probe; "
    "test -f /tmp/sdix-scratch-probe; "
    "rm /tmp/sdix-scratch-probe"
)


def build_command(image: str) -> list[str]:
    if not IMAGE_RE.fullmatch(image):
        raise ValueError("Image must be preloaded and pinned as name@sha256:<64 hex characters>.")
    return [
        "docker", "run", "--rm", "--runtime=runsc", "--network=none",
        "--read-only", "--user=65534:65534", "--cap-drop=ALL",
        "--security-opt=no-new-privileges", "--pids-limit=32",
        "--memory=128m", "--cpus=0.5",
        "--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=16m",
        image, "sh", "-c", FIXED_TEST,
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the fixed SDIX sandbox smoke test.")
    parser.add_argument("--run", action="store_true", help="Explicitly run the container smoke test.")
    parser.add_argument("--image", default=os.environ.get("SDIX_SANDBOX_TEST_IMAGE"))
    args = parser.parse_args()

    if not args.run:
        print("Dry-run only. Pass --run and a digest-pinned preloaded image to execute.")
        return 0
    if not args.image:
        print("ERROR: provide --image or SDIX_SANDBOX_TEST_IMAGE.", file=sys.stderr)
        return 2
    try:
        command = build_command(args.image)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    print("Running fixed smoke workload with explicit runsc; no fallback runtime.")
    result = subprocess.run(command, check=False, capture_output=True, text=True, timeout=45)
    if result.stdout:
        print(result.stdout, end="")
    if result.stderr:
        print(result.stderr, file=sys.stderr, end="")
    if result.returncode != 0:
        print(f"Sandbox smoke test failed (exit {result.returncode}).", file=sys.stderr)
        return result.returncode or 1
    if "SDIX_SANDBOX_SMOKE_OK" not in result.stdout:
        print("ERROR: expected success marker missing.", file=sys.stderr)
        return 1
    print("Smoke test passed: fixed command completed; root FS write was denied; scratch write worked.")
    print("Configuration uses network=none. This is a smoke test, not a security certification.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
