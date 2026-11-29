import tempfile
import unittest
from unittest.mock import patch

from preflight import run_checks, check_scratch


class PreflightTests(unittest.TestCase):
    def test_ready_is_false_when_any_check_fails(self):
        with patch("preflight.check_linux", return_value=(True, "Linux")), \
             patch("preflight.check_cgroup_v2", return_value=(True, "present")), \
             patch("preflight.check_runsc", return_value=(True, "version")), \
             patch("preflight.check_docker", return_value=(False, "daemon unavailable")), \
             patch("preflight.check_scratch", return_value=(True, "space")):
            result = run_checks("/tmp/sdix-test-scratch")
        self.assertFalse(result["ready"])
        self.assertEqual(len(result["checks"]), 5)

    def test_ready_requires_all_checks(self):
        with patch("preflight.check_linux", return_value=(True, "Linux")), \
             patch("preflight.check_cgroup_v2", return_value=(True, "present")), \
             patch("preflight.check_runsc", return_value=(True, "version")), \
             patch("preflight.check_docker", return_value=(True, "configured")), \
             patch("preflight.check_scratch", return_value=(True, "space")):
            result = run_checks("/tmp/sdix-test-scratch")
        self.assertTrue(result["ready"])

    def test_scratch_check_handles_stat_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch("preflight.os.statvfs", side_effect=PermissionError("denied")):
                ok, detail = check_scratch(directory)
        self.assertFalse(ok)
        self.assertIn("denied", detail)


if __name__ == "__main__":
    unittest.main()
