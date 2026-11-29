"""Tests for the sandbox smoke-test command builder; no Docker is invoked."""
import unittest

from sandbox_smoke import build_command, FIXED_TEST


class SandboxSmokeCommandTests(unittest.TestCase):
    def test_runtime_and_security_options_are_explicit(self):
        cmd = build_command("busybox@sha256:" + "a" * 64)
        self.assertIn("--runtime=runsc", cmd)
        self.assertIn("--network=none", cmd)
        self.assertIn("--read-only", cmd)
        self.assertIn("--cap-drop=ALL", cmd)
        self.assertIn("--security-opt=no-new-privileges", cmd)
        self.assertIn("--pids-limit=32", cmd)
        self.assertIn("--memory=128m", cmd)
        self.assertIn("--cpus=0.5", cmd)
        self.assertIn("--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=16m", cmd)
        self.assertEqual(cmd[-3:], ["sh", "-c", FIXED_TEST])

    def test_requires_digest_pin(self):
        with self.assertRaises(ValueError):
            build_command("busybox:latest")
        with self.assertRaises(ValueError):
            build_command("busybox@sha256:short")

    def test_command_is_fixed_not_user_input(self):
        cmd = build_command("busybox@sha256:" + "b" * 64)
        self.assertNotIn("bash", cmd)
        self.assertEqual(cmd[-1], FIXED_TEST)


if __name__ == "__main__":
    unittest.main()
