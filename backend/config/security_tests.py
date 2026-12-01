"""Regression tests for the platform's security hardening."""

import os
import subprocess
import sys
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, RequestFactory, SimpleTestCase, TestCase, override_settings
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.test import APIClient

from apps.authn.services import create_api_key
from apps.common.validators import validate_json_bounds
from apps.datasets.models import Dataset
from apps.organizations.models import Membership, Organization
from config.exceptions import api_exception_handler\nfrom config.middleware import RequestBodyLimitMiddleware

User = get_user_model()
BACKEND_DIR = Path(__file__).resolve().parent.parent


def _import_settings(**env):
    """Import config.settings in a clean interpreter and report the outcome."""
    child_env = {k: v for k, v in os.environ.items() if not k.startswith(('DJANGO_', 'SDIX_')) and k not in {'DATABASE_URL', 'REDIS_URL'}}
    child_env.update(env)
    return subprocess.run(
        [sys.executable, '-c', 'import config.settings'],
        cwd=BACKEND_DIR,
        env=child_env,
        capture_output=True,
        text=True,
        timeout=60,
    )


class ProductionSettingsGuardTests(SimpleTestCase):
    GOOD_SECRET = 'k9' * 30
    GOOD_HOSTS = 'api.example.com'

    def test_valid_production_configuration_starts(self):
        result = _import_settings(
            SDIX_ENVIRONMENT='production', DJANGO_DEBUG='false',
            DJANGO_SECRET_KEY=self.GOOD_SECRET, DJANGO_ALLOWED_HOSTS=self.GOOD_HOSTS,
            DATABASE_URL='postgres://sdix:ci-password@localhost:5432/sdix',
            REDIS_URL='redis://localhost:6379/0',
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_production_requires_database_url(self):
        result = _import_settings(
            SDIX_ENVIRONMENT='production', DJANGO_DEBUG='false',
            DJANGO_SECRET_KEY=self.GOOD_SECRET, DJANGO_ALLOWED_HOSTS=self.GOOD_HOSTS,
            REDIS_URL='redis://localhost:6379/0',
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('DATABASE_URL', result.stderr)

    def test_production_requires_redis_url(self):
        result = _import_settings(
            SDIX_ENVIRONMENT='production', DJANGO_DEBUG='false',
            DJANGO_SECRET_KEY=self.GOOD_SECRET, DJANGO_ALLOWED_HOSTS=self.GOOD_HOSTS,
            DATABASE_URL='postgres://sdix:ci-password@localhost:5432/sdix',
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('REDIS_URL', result.stderr)

    def test_production_rejects_debug_enabled(self):
        result = _import_settings(
            SDIX_ENVIRONMENT='production', DJANGO_DEBUG='true',
            DJANGO_SECRET_KEY=self.GOOD_SECRET, DJANGO_ALLOWED_HOSTS=self.GOOD_HOSTS,
            DATABASE_URL='postgres://sdix:ci-password@localhost:5432/sdix',
            REDIS_URL='redis://localhost:6379/0',
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('DJANGO_DEBUG', result.stderr)

    def test_placeholder_secret_from_example_file_is_rejected(self):
        result = _import_settings(
            DJANGO_DEBUG='false',
            DJANGO_SECRET_KEY='replace-with-a-generated-secret-that-is-long-enough-to-pass-length',
            DJANGO_ALLOWED_HOSTS=self.GOOD_HOSTS,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('DJANGO_SECRET_KEY', result.stderr)

    def test_short_secret_is_rejected(self):
        result = _import_settings(
            DJANGO_DEBUG='false', DJANGO_SECRET_KEY='short', DJANGO_ALLOWED_HOSTS=self.GOOD_HOSTS,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('DJANGO_SECRET_KEY', result.stderr)

    def test_wildcard_allowed_hosts_is_rejected(self):
        result = _import_settings(
            DJANGO_DEBUG='false', DJANGO_SECRET_KEY=self.GOOD_SECRET, DJANGO_ALLOWED_HOSTS='*',
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('DJANGO_ALLOWED_HOSTS', result.stderr)

    def test_development_mode_still_allows_the_local_key(self):
        result = _import_settings(DJANGO_DEBUG='true')
        self.assertEqual(result.returncode, 0, result.stderr)


class SecureDefaultsTests(SimpleTestCase):
    def test_default_permission_denies_anonymous_access(self):
        first = settings.REST_FRAMEWORK['DEFAULT_PERMISSION_CLASSES'][0]
        self.assertTrue(first.endswith('.IsAuthenticated'), first)

    def test_exception_handler_is_registered(self):
        self.assertEqual(
            settings.REST_FRAMEWORK['EXCEPTION_HANDLER'], 'config.exceptions.api_exception_handler',
        )


class RequestBodyLimitTests(TestCase):
    @override_settings(SDIX_MAX_REQUEST_BODY_BYTES=1000)
    def test_oversized_json_body_is_rejected_before_parsing(self):
        response = self.client.post(
            '/api/v1/organizations/', data='{"x":"' + 'a' * 2000 + '"}', content_type='application/json',
        )
        self.assertEqual(response.status_code, 413)

    @override_settings(SDIX_MAX_REQUEST_BODY_BYTES=1000)
    def test_small_json_body_is_not_blocked_by_the_limit(self):
        response = self.client.post('/api/v1/organizations/', data='{}', content_type='application/json')
        self.assertNotEqual(response.status_code, 413)

    @override_settings(SDIX_MAX_UPLOAD_BYTES=1000)
    def test_oversized_multipart_body_is_rejected(self):
        upload = SimpleUploadedFile('big.csv', b'a,b\n' + b'1,2\n' * 400_000)
        response = self.client.post(
            '/api/v1/datasets/00000000-0000-0000-0000-000000000000/uploads/', {'file': upload},
        )
        self.assertEqual(response.status_code, 413)

    def test_invalid_content_length_is_a_client_error(self):
        response = self.client.post(
            '/api/v1/organizations/', data='{}', content_type='application/json', CONTENT_LENGTH='not-a-number',
        )
        self.assertEqual(response.status_code, 400)


class ResponseHeaderTests(TestCase):
    def test_api_responses_are_uncacheable_and_locked_down(self):
        response = self.client.get('/health/live/')
        self.assertEqual(response['Cache-Control'], 'no-store')
        self.assertEqual(response['Content-Security-Policy'], "default-src 'none'; frame-ancestors 'none'")
        self.assertEqual(response['Cross-Origin-Resource-Policy'], 'same-origin')
        self.assertIn('camera=()', response['Permissions-Policy'])
        self.assertEqual(response['X-Content-Type-Options'], 'nosniff')

    def test_authenticated_api_errors_also_carry_the_headers(self):
        response = self.client.get('/api/v1/organizations/')
        self.assertIn(response.status_code, {401, 403})
        self.assertEqual(response['Cache-Control'], 'no-store')

    def test_admin_pages_do_not_get_the_api_content_security_policy(self):
        response = self.client.get('/admin/login/')
        self.assertNotIn('Content-Security-Policy', response)


class HealthProbeRedirectTests(SimpleTestCase):
    @override_settings(SECURE_SSL_REDIRECT=True)
    def test_health_probes_are_not_redirected_to_https_but_the_api_is(self):
        client = Client()
        self.assertEqual(client.get('/health/live/').status_code, 200)
        self.assertEqual(client.get('/api/v1/organizations/').status_code, 301)


class ExceptionHandlerTests(TestCase):
    def test_django_validation_error_becomes_a_400_with_field_errors(self):
        response = api_exception_handler(DjangoValidationError({'name': ['Already exists.']}), {})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data, {'name': ['Already exists.']})

    def test_django_validation_error_without_fields_becomes_a_400(self):
        response = api_exception_handler(DjangoValidationError('Revocation is permanent.'), {})
        self.assertEqual(response.status_code, 400)

    def test_drf_exceptions_are_handled_as_before(self):
        response = api_exception_handler(DRFValidationError({'x': ['bad']}), {})
        self.assertEqual(response.status_code, 400)

    def test_unexpected_exceptions_are_not_swallowed(self):
        self.assertIsNone(api_exception_handler(RuntimeError('boom'), {}))

    def test_pathologically_nested_json_is_a_400_not_a_500(self):
        user = User.objects.create_user(username='nest-owner', password='Strong-password-123')
        org = Organization.objects.create(name='Nest org', slug='nest-org')
        Membership.objects.create(organization=org, user=user, role='owner')
        client = APIClient()
        client.force_authenticate(user)
        body = '[' * 200_000 + ']' * 200_000
        response = client.post(
            f'/api/v1/organizations/{org.pk}/datasets/', data=body, content_type='application/json',
        )
        self.assertEqual(response.status_code, 400)


class OperationsEndpointIsolationTests(TestCase):
    def test_api_keys_cannot_read_global_operations_metrics(self):
        staff = User.objects.create_user(username='ops-staff', password='Strong-password-123', is_staff=True)
        org = Organization.objects.create(name='Ops org', slug='ops-org')
        Membership.objects.create(organization=org, user=staff, role='owner')
        _, token = create_api_key(organization=org, user=staff, name='ops', scopes=['datasets.read'])

        response = APIClient().get('/api/v1/operations/inspections/', HTTP_AUTHORIZATION=f'Bearer {token}')
        self.assertEqual(response.status_code, 403)

    def test_staff_session_can_still_read_operations_metrics(self):
        staff = User.objects.create_user(username='ops-staff-2', password='Strong-password-123', is_staff=True)
        client = APIClient()
        client.force_authenticate(staff)
        self.assertEqual(client.get('/api/v1/operations/inspections/').status_code, 200)


class LineageQueryValidationTests(TestCase):
    def test_non_uuid_version_filter_is_a_400_not_a_500(self):
        user = User.objects.create_user(username='lineage-owner', password='Strong-password-123')
        org = Organization.objects.create(name='Lineage org', slug='lineage-org')
        Membership.objects.create(organization=org, user=user, role='owner')
        dataset = Dataset.objects.create(organization=org, name='Lineage dataset', created_by=user)
        client = APIClient()
        client.force_authenticate(user)
        response = client.get(f'/api/v1/datasets/{dataset.pk}/lineage/?version_id=not-a-uuid')
        self.assertEqual(response.status_code, 400)
        self.assertIn('version_id', response.data)


class JSONBoundsTests(SimpleTestCase):
    def test_small_document_is_accepted(self):
        value = {'a': [1, 2, {'b': 'c'}]}
        self.assertEqual(validate_json_bounds(value, max_bytes=1000, max_depth=5), value)

    def test_excess_depth_is_rejected(self):
        value = current = {}
        for _ in range(20):
            current['n'] = {}
            current = current['n']
        with self.assertRaises(DRFValidationError):
            validate_json_bounds(value, max_bytes=10_000, max_depth=10)

    def test_excess_size_is_rejected(self):
        with self.assertRaises(DRFValidationError):
            validate_json_bounds({'blob': 'x' * 2000}, max_bytes=1000, max_depth=5)

    def test_multibyte_content_is_measured_in_bytes(self):
        with self.assertRaises(DRFValidationError):
            validate_json_bounds({'s': '€' * 400}, max_bytes=1000, max_depth=5)
