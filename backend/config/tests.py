from unittest.mock import patch

from django.test import TestCase
from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase

from config.deployment_config import validate_production_infrastructure


class ProductionInfrastructureConfigTests(SimpleTestCase):
    def test_debug_mode_allows_local_database_and_cache_fallbacks(self):
        validate_production_infrastructure(
            debug=True,
            database_url="",
            redis_url="",
        )

    def test_production_requires_database_url(self):
        with self.assertRaisesMessage(ImproperlyConfigured, "DATABASE_URL"):
            validate_production_infrastructure(
                debug=False,
                database_url="",
                redis_url="redis://cache.example.invalid/0",
            )

    def test_production_rejects_non_postgresql_database(self):
        with self.assertRaisesMessage(ImproperlyConfigured, "PostgreSQL"):
            validate_production_infrastructure(
                debug=False,
                database_url="sqlite:///sdix.sqlite3",
                redis_url="redis://cache.example.invalid/0",
            )

    def test_production_requires_shared_redis(self):
        with self.assertRaisesMessage(ImproperlyConfigured, "REDIS_URL"):
            validate_production_infrastructure(
                debug=False,
                database_url="postgresql://db.example.invalid/sdix",
                redis_url="",
            )

    def test_production_rejects_invalid_redis_url(self):
        with self.assertRaisesMessage(ImproperlyConfigured, "redis://"):
            validate_production_infrastructure(
                debug=False,
                database_url="postgresql://db.example.invalid/sdix",
                redis_url="http://cache.example.invalid/0",
            )

    def test_production_accepts_postgresql_and_redis(self):
        validate_production_infrastructure(
            debug=False,
            database_url="postgresql://db.example.invalid/sdix",
            redis_url="rediss://cache.example.invalid/0",
        )


class HealthEndpointTests(TestCase):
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
