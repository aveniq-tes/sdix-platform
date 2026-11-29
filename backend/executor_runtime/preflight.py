"""Read-only host preflight for the SDIX isolated executor prototype.

This script does not start containers, run researcher code, or change host state.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
from pathlib import Path


def check_linux():
    system = platform.system()
    return system == "Linux", system


def check_cgroup_v2():
    path = Path("/sys/fs/cgroup/cgroup.controllers")
    return path.exists(), str(path)


def check_runsc():
    executable = shutil.which("runsc")
    if not executable:
        return False, "runsc executable not found"
    try:
        result = subprocess.run([executable, "--version"], capture_output=True, text=True, timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)
    if result.returncode != 0:
        return False, result.stderr.strip() or "runsc version command failed"
    return True, (result.stdout or result.stderr).strip()


def check_docker():
    executable = shutil.which("docker")
    if not executable:
        return False, "docker CLI not found"
    try:
        result = subprocess.run([executable, "info", "--format", "{{json .Runtimes}}"], capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)
    if result.returncode != 0:
        return False, result.stderr.strip() or "Docker daemon unavailable"
    try:
        runtimes = json.loads(result.stdout)
    except json.JSONDecodeError:
        return False, "Docker returned invalid runtime metadata"
    if "runsc" not in runtimes:
        return False, "Docker runtime runsc is not configured"
    return True, "Docker daemon reachable; runsc runtime configured"


def check_scratch(path):
    target = Path(path)
    try:
        target.mkdir(parents=True, exist_ok=True)
        stats = os.statvfs(target)
    except OSError as exc:
        return False, str(exc)
    available = stats.f_bavail * stats.f_frsize
    if available < 5 * 1024**3:
        return False, "Less than 5 GiB available: " + str(available // (1024**3)) + " GiB"
    return True, str(available // (1024**3)) + " GiB available"


def run_checks(scratch):
    checks = [
        ("linux_host", check_linux),
        ("cgroup_v2", check_cgroup_v2),
        ("gvisor_runsc", check_runsc),
        ("docker_runsc_runtime", check_docker),
        ("scratch_capacity", lambda: check_scratch(scratch)),
    ]
    output = []
    for name, fn in checks:
        ok, detail = fn()
        output.append({"check": name, "ok": bool(ok), "detail": str(detail)})
    return {"ready": all(item["ok"] for item in output), "checks": output}


def main():
    parser = argparse.ArgumentParser(description="Read-only SDIX executor host readiness checks")
    parser.add_argument("--scratch", default="/var/lib/sdix-executor/scratch", help="Scratch path to inspect/create")
    parser.add_argument("--json", action="store_true", help="Print JSON result")
    args = parser.parse_args()
    result = run_checks(args.scratch)
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        for item in result["checks"]:
            print(("PASS" if item["ok"] else "FAIL") + " " + item["check"] + ": " + item["detail"])
        print("READY" if result["ready"] else "NOT READY")
    return 0 if result["ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
