"""Tests validate probe command construction without Docker."""
import unittest

from isolation_probe import build_command, WORKLOAD


class IsolationProbeTests(unittest.TestCase):
    def test_controls_are_explicit(self):
        cmd = build_command("python@sha256:" + "c" * 64)
        for flag in (
            "--runtime=runsc", "--network=none", "--read-only", "--user=65534:65534",
            "--cap-drop=ALL", "--security-opt=no-new-privileges", "--pids-limit=32",
            "--memory=128m", "--cpus=0.5",
            "--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=16m",
        ):
            self.assertIn(flag, cmd)
        self.assertIn("--entrypoint=python", cmd)
        self.assertEqual(cmd[-2:], ["-c", WORKLOAD])

    def test_rejects_mutable_or_invalid_images(self):
        for image in ("python:latest", "python:3", "python@sha256:bad"):
            with self.subTest(image=image), self.assertRaises(ValueError):
                build_command(image)

    def test_workload_checks_mount_and_network_boundaries(self):
        self.assertIn("/proc/self/mountinfo", WORKLOAD)
        self.assertIn("noexec", WORKLOAD)
        self.assertIn("/tmp/sdix-probe-scratch", WORKLOAD)
        self.assertIn("1.1.1.1", WORKLOAD)


if __name__ == "__main__":
    unittest.main()
