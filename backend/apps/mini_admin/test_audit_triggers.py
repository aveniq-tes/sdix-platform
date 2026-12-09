import unittest

from django.db import DatabaseError, connection, transaction
from django.test import TransactionTestCase

from .audit import record_mini_admin_event
from .models import MiniAdminAuditLog


@unittest.skipUnless(
    connection.vendor == "postgresql",
    "PostgreSQL Mini Admin audit trigger regression",
)
class MiniAdminAuditDatabaseGuardTests(TransactionTestCase):
    def test_direct_sql_update_is_rejected(self):
        event = record_mini_admin_event(event_type="test.append_only")

        with self.assertRaises(DatabaseError):
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(
                        "UPDATE "
                        f'"{MiniAdminAuditLog._meta.db_table}" '
                        "SET event_type = %s WHERE id = %s",
                        ["tampered", event.pk],
                    )

        event.refresh_from_db()
        self.assertEqual(event.event_type, "test.append_only")