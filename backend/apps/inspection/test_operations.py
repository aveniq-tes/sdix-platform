import uuid
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.authn.services import create_api_key
from apps.organizations.models import Membership, Organization
from .models import InspectionOutboxEvent
from .tasks import (
    WORKER_HEARTBEAT_CACHE_KEY,
    recover_stale_inspections_task,
)

User = get_user_model()


class InspectionOperationsTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.admin = User.objects.create_superuser(
            username="ops-admin",
            email="ops@example.com",
            password="Strong-password-123",
        )
        self.member = User.objects.create_user(
            username="ops-member",
            password="Strong-password-123",
        )

    def test_recovery_task_records_worker_heartbeat(self):
        with patch("apps.inspection.tasks.find_stale_inspection_ids", return_value=[]):
            result = recover_stale_inspections_task.run()

        self.assertEqual(result, {"dispatched": 0})
        self.assertIsNotNone(cache.get(WORKER_HEARTBEAT_CACHE_KEY))

    def test_operations_endpoint_requires_staff_access(self):
        self.client.force_authenticate(self.member)
        response = self.client.get("/api/v1/operations/inspections/")
        self.assertEqual(response.status_code, 403)

    def test_operations_endpoint_rejects_staff_users_authenticated_by_api_key(self):
        organization = Organization.objects.create(
            name="Operations Key Lab",
            slug="operations-key-lab",
        )
        Membership.objects.create(
            organization=organization,
            user=self.admin,
            role=Membership.Role.OWNER,
        )
        _, token = create_api_key(
            organization=organization,
            user=self.admin,
            name="staff operations key",
            scopes=[],
        )
        self.client.force_authenticate(None)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")

        response = self.client.get("/api/v1/operations/inspections/")

        self.assertEqual(response.status_code, 403)

    def test_operations_endpoint_reports_missing_worker_heartbeat(self):
        self.client.force_authenticate(self.admin)
        response = self.client.get("/api/v1/operations/inspections/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["status"], "degraded")
        self.assertEqual(response.data["worker"]["status"], "stale_or_unknown")
        self.assertIn(
            "inspection_worker_heartbeat_missing_or_stale",
            response.data["alerts"],
        )

    def test_operations_endpoint_reports_heartbeat_and_dead_letters(self):
        cache.set(
            WORKER_HEARTBEAT_CACHE_KEY,
            timezone.now().isoformat(),
            timeout=180,
        )
        InspectionOutboxEvent.objects.create(
            event_type="inspection.execute",
            aggregate_id=uuid.uuid4(),
            payload={"run_id": "sensitive-internal-value"},
            status=InspectionOutboxEvent.Status.DEAD,
            next_attempt_at=timezone.now() - timedelta(minutes=5),
            last_error="broker_dispatch_failed",
        )

        self.client.force_authenticate(self.admin)
        response = self.client.get("/api/v1/operations/inspections/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["worker"]["status"], "healthy")
        self.assertEqual(response.data["outbox"]["dead_letter"], 1)
        self.assertIn("outbox_dead_letter_events_present", response.data["alerts"])
        self.assertNotIn("sensitive-internal-value", str(response.data))
        self.assertNotIn("payload", response.data["outbox"])
