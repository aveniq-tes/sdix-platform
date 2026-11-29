"""Opt-in sandbox isolation probe with a fixed, benign Python workload.

Requires a trusted preloaded Python image pinned by digest. No user code is accepted.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys

IMAGE_RE = re.compile(r"^.+@sha256:[0-9a-f]{64}$")
WORKLOAD = r"""
import os, socket, sys
marker = "SDIX_ISOLATION_PROBE_OK"
# Verify the mount flags directly, not merely the non-root write permission.
mounts = {}
with open("/proc/self/mountinfo", "r") as f:
    for line in f:
        fields = line.split()
        if len(fields) > 5:
            mounts[fields[4]] = set(fields[5].split(","))
if "ro" not in mounts.get("/", set()):
    print("FAIL: root mount is not read-only", file=sys.stderr)
    sys.exit(10)
tmp_flags = mounts.get("/tmp", set())
if not {"rw", "noexec", "nosuid", "nodev"}.issubset(tmp_flags):
    print("FAIL: scratch mount flags are incomplete", file=sys.stderr)
    sys.exit(12)
# The designated temporary filesystem is usable and cleaned up.
p = "/tmp/sdix-probe-scratch"
with open(p, "w") as f:
    f.write("scratch")
assert os.path.exists(p)
os.unlink(p)
# Network namespace should have no route; any successful connect is a failure.
s = socket.socket()
s.settimeout(2.0)
try:
    s.connect(("1.1.1.1", 443))
except OSError:
    pass
else:
    print("FAIL: outbound network connection succeeded", file=sys.stderr)
    sys.exit(11)
finally:
    s.close()
print(marker)
"""


def build_command(image: str) -> list[str]:
    if not IMAGE_RE.fullmatch(image):
        raise ValueError("Image must be preloaded and pinned as name@sha256:<64 hex characters>.")
    return [
        "docker", "run", "--rm", "--runtime=runsc", "--network=none",
        "--read-only", "--user=65534:65534", "--cap-drop=ALL",
        "--security-opt=no-new-privileges", "--pids-limit=32",
        "--memory=128m", "--cpus=0.5",
        "--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=16m",
        "--entrypoint=python", image, "-c", WORKLOAD,
    ]


def run_probe(image: str) -> int:
    try:
        command = build_command(image)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    try:
        result = subprocess.run(command, check=False, capture_output=True, text=True, timeout=20)
    except subprocess.TimeoutExpired:
        print("FAIL: sandbox probe exceeded 20 seconds.", file=sys.stderr)
        return 1
    if result.stdout:
        print(result.stdout, end="")
    if result.stderr:
        print(result.stderr, file=sys.stderr, end="")
    if result.returncode != 0 or "SDIX_ISOLATION_PROBE_OK" not in result.stdout:
        print(f"FAIL: probe returned {result.returncode} or marker missing.", file=sys.stderr)
        return 1
    print("Probe passed: root write blocked, scratch usable, outbound connection blocked.")
    print("This is limited evidence only—not a sandbox security certification.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Run fixed sandbox isolation probes.")
    parser.add_argument("--run", action="store_true", help="Explicitly start the test container.")
    parser.add_argument("--image", default=os.environ.get("SDIX_SANDBOX_TEST_IMAGE"))
    args = parser.parse_args()
    if not args.run:
        print("Dry-run only. Use --run and a digest-pinned preloaded Python image.")
        return 0
    if not args.image:
        print("ERROR: provide --image or SDIX_SANDBOX_TEST_IMAGE.", file=sys.stderr)
        return 2
    return run_probe(args.image)


if __name__ == "__main__":
    raise SystemExit(main())
