from unittest.mock import patch

from django.core.cache import cache
from django.test import SimpleTestCase
from django.urls import reverse


class HealthEndpointTests(SimpleTestCase):
    def test_liveness_endpoint_is_lightweight(self):
        with patch("config.urls.connection.ensure_connection", side_effect=AssertionError("liveness must not check database")):
            response = self.client.get("/health/live/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok", "service": "sdix-platform"})

    def test_legacy_health_endpoint_remains_liveness(self):
        response = self.client.get("/health/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "ok")

    def test_readiness_reports_database_and_cache(self):
        response = self.client.get("/health/ready/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "ready")
        self.assertEqual(response.json()["checks"], {"database": "ok", "cache": "ok"})

    def test_readiness_returns_503_when_database_is_unavailable(self):
        with patch("config.urls.connection.ensure_connection", side_effect=RuntimeError("database unavailable")):
            response = self.client.get("/health/ready/")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["status"], "not_ready")
        self.assertEqual(response.json()["checks"]["database"], "error")

    def test_readiness_returns_503_when_cache_is_unavailable(self):
        with patch("config.urls.cache.set", side_effect=RuntimeError("cache unavailable")):
            response = self.client.get("/health/ready/")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["status"], "not_ready")
        self.assertEqual(response.json()["checks"]["cache"], "error")
