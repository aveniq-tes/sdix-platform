import unittest

from django.contrib.auth import get_user_model
from django.db import DatabaseError, connection, transaction
from django.test import TransactionTestCase

from apps.organizations.models import Organization
from apps.audit.services import record_event

User = get_user_model()


@unittest.skipUnless(
    connection.vendor == "postgresql",
    "PostgreSQL append-only trigger regression",
)
class AuditEventDatabaseGuardTests(TransactionTestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="postgres-audit-test", password="Strong-password-123"
        )
        self.org = Organization.objects.create(
            name="Postgres audit org", slug="postgres-audit-org"
        )
        self.event = record_event(
            organization=self.org,
            actor=self.user,
            event_type="immutable.created",
            target_type="test",
            target_id="pg-audit",
        )

    def test_direct_sql_update_and_delete_are_rejected(self):
        with self.assertRaises(DatabaseError):
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(
                        "UPDATE audit_auditevent SET event_type = %s WHERE id = %s",
                        ["tampered", self.event.pk],
                    )

        with self.assertRaises(DatabaseError):
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(
                        "DELETE FROM audit_auditevent WHERE id = %s",
                        [self.event.pk],
                    )

        self.event.refresh_from_db()
        self.assertEqual(self.event.event_type, "immutable.created")