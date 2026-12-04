"""Shared serialization for policy evaluation and grant lifecycle mutation.

Grant decisions are selected from a set of matching grants.  Locking only the
grant that an initial read selected is insufficient: a concurrently approved
grant can become the new selection, or the selected grant can be revoked.
Both policy evaluation and grant lifecycle writes therefore take the same
transaction-scoped advisory lock for the grant search scope first.  The lock is
held until the protected operation's transaction commits or rolls back.

The key is deliberately scoped to organization, dataset, action and purpose so
unrelated tenants/resources can still evaluate policy concurrently.  This is
application-level serialization, not a replacement for database row security or
for protecting direct SQL that bypasses these code paths.  ORM bulk writes that
would skip model validation are refused by
``apps.policy.models.GrantLifecycleQuerySet``.
"""

import hashlib

from django.db import connection

_GRANT_SCOPE_NAMESPACE = "sdix.policy.grant-scope.v1"


def grant_scope_lock_id(*, organization_id, dataset_id, action, purpose):
    """Return a stable signed 64-bit PostgreSQL advisory-lock key."""
    raw = "|".join(
        [
            _GRANT_SCOPE_NAMESPACE,
            str(organization_id),
            str(dataset_id),
            str(action),
            str(purpose),
        ]
    ).encode("utf-8")
    return int.from_bytes(hashlib.sha256(raw).digest()[:8], "big", signed=True)


def acquire_grant_scope_lock(*, organization_id, dataset_id, action, purpose):
    """Acquire the transaction-scoped grant lock on PostgreSQL.

    SQLite has no row/advisory lock semantics, so this is a documented no-op
    there.  SQLite tests can verify ordering and rollback but cannot establish
    PostgreSQL concurrency correctness.
    """
    if connection.vendor != "postgresql":
        return None
    key = grant_scope_lock_id(
        organization_id=organization_id,
        dataset_id=dataset_id,
        action=action,
        purpose=purpose,
    )
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [key])
    return key
