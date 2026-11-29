"""PostgreSQL-only tests for executor claim and lease-recovery locking.

These tests deliberately use independent database connections. SQLite's
select_for_update implementation cannot verify the production lock protocol.
"""
import threading
from concurrent.futures import ThreadPoolExecutor

from django.contrib.auth import get_user_model
from django.db import close_old_connections, connection, connections
from django.test import TransactionTestCase, skipUnlessDBFeature

from apps.organizations.models import Membership, Organization
from apps.projects.models import ResearchProject
from apps.research_activity.models import ReproducibilitySnapshot
from .attempt_models import ExecutionAttempt, ExecutionEvent, issue_executor_credential
from .executor_services import claim_next_attempt, heartbeat_attempt
from .lifecycle_services import (
    acknowledge_cancel, finish_attempt, recover_expired_attempts,
    request_cancel, start_attempt,
)
from .models import ExecutionEnvironment, ResearchExecution


@skipUnlessDBFeature("has_select_for_update")
class PostgresExecutorConcurrencyTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        if connection.vendor != "postgresql":
            self.skipTest("Concurrency guarantees require PostgreSQL row locks.")
        user_model = get_user_model()
        self.user = user_model.objects.create_user(
            username="pg-concurrency-owner",
            password="Strong-test-password-123",
        )
        self.organization = Organization.objects.create(
            name="Postgres Concurrency Lab", slug="pg-concurrency-lab",
        )
        Membership.objects.create(
            organization=self.organization, user=self.user,
            role=Membership.Role.OWNER,
        )
        self.project = ResearchProject.objects.create(
            organization=self.organization, title="Concurrency study",
            created_by=self.user,
        )
        manifest = {
            "schema_version": "sdix.research-manifest.v1",
            "project": {"id": str(self.project.pk)},
        }
        self.snapshot = ReproducibilitySnapshot.objects.create(
            project=self.project, sequence=1, manifest=manifest,
            manifest_sha256=ReproducibilitySnapshot.digest_manifest(manifest),
            created_by=self.user,
        )
        self.environment = ExecutionEnvironment.objects.create(
            organization=self.organization, name="Concurrency Python",
            runtime="python", runtime_version="3.12", created_by=self.user,
        )
        self.credentials = [
            issue_executor_credential("pg-worker-a")[0],
            issue_executor_credential("pg-worker-b")[0],
        ]

    def create_queued_execution(self):
        execution = ResearchExecution.objects.create(
            project=self.project, snapshot=self.snapshot,
            environment=self.environment,
            snapshot_sha256=self.snapshot.manifest_sha256,
            environment_sha256=self.environment.profile_sha256,
            entrypoint="main.py", requested_by=self.user,
            state=ResearchExecution.State.QUEUED,
        )
        return ExecutionAttempt.objects.create(
            execution=execution, attempt_number=1,
            snapshot_sha256=execution.snapshot_sha256,
            environment_sha256=execution.environment_sha256,
            state=ExecutionAttempt.State.QUEUED,
        )

    def run_concurrently(self, callables):
        barrier = threading.Barrier(len(callables))

        def run(fn):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                try:
                    return fn()
                except Exception as exc:
                    return exc
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=len(callables)) as pool:
            futures = [pool.submit(run, fn) for fn in callables]
            return [future.result(timeout=30) for future in futures]

    def test_two_workers_claim_two_distinct_attempts_without_double_claim(self):
        self.create_queued_execution()
        self.create_queued_execution()
        credential_ids = [item.pk for item in self.credentials]

        def claim(credential_id):
            from .attempt_models import ExecutorCredential
            credential = ExecutorCredential.objects.get(pk=credential_id)
            result = claim_next_attempt(credential)
            return result["attempt_id"] if result else None

        claimed_ids = self.run_concurrently([
            lambda: claim(credential_ids[0]),
            lambda: claim(credential_ids[1]),
        ])

        self.assertEqual(len(set(claimed_ids)), 2)
        self.assertEqual(ExecutionAttempt.objects.filter(
            state=ExecutionAttempt.State.CLAIMED,
        ).count(), 2)
        self.assertEqual(ExecutionEvent.objects.filter(
            event_type="execution.claimed",
        ).count(), 2)

    def test_concurrent_recovery_creates_only_one_retry_for_expired_attempt(self):
        from django.utils import timezone
        from datetime import timedelta

        attempt = self.create_queued_execution()
        credential = self.credentials[0]
        claimed = claim_next_attempt(credential)
        attempt.refresh_from_db()
        attempt.lease_expires_at = timezone.now() - timedelta(seconds=1)
        attempt.save(update_fields=["lease_expires_at"])

        results = self.run_concurrently([
            recover_expired_attempts,
            recover_expired_attempts,
        ])

        attempt.refresh_from_db()
        self.assertEqual(attempt.state, ExecutionAttempt.State.LEASE_EXPIRED)
        self.assertEqual(ExecutionAttempt.objects.filter(
            execution=attempt.execution,
        ).count(), 2)
        self.assertEqual(
            ExecutionAttempt.objects.filter(
                execution=attempt.execution,
                state=ExecutionAttempt.State.QUEUED,
            ).count(),
            1,
        )
        self.assertEqual(
            ExecutionEvent.objects.filter(
                execution=attempt.execution,
                event_type="execution.retry_queued",
            ).count(),
            1,
        )


    def test_heartbeat_racing_with_expiry_recovery_has_one_valid_winner(self):
        from datetime import timedelta
        from django.utils import timezone
        from rest_framework.exceptions import ValidationError

        attempt = self.create_queued_execution()
        credential = self.credentials[0]
        claim = claim_next_attempt(credential)
        attempt.refresh_from_db()
        # The lease is still valid at wall-clock time, but the recovery worker
        # evaluates it against a deterministic future cutoff.
        recovery_cutoff = timezone.now() + timedelta(seconds=60)

        def heartbeat():
            return heartbeat_attempt(
                credential, attempt.pk, claim["lease_token"], lease_seconds=180,
            )

        def recover():
            return recover_expired_attempts(now=recovery_cutoff)

        results = self.run_concurrently([heartbeat, recover])
        attempt.refresh_from_db()
        attempt.execution.refresh_from_db()

        self.assertFalse(isinstance(results[1], Exception), results[1])
        heartbeat_succeeded = not isinstance(results[0], Exception)
        if heartbeat_succeeded:
            self.assertEqual(attempt.state, ExecutionAttempt.State.CLAIMED)
            self.assertGreater(attempt.lease_expires_at, recovery_cutoff)
            self.assertEqual(attempt.execution.state, ResearchExecution.State.QUEUED)
            self.assertEqual(
                ExecutionAttempt.objects.filter(execution=attempt.execution).count(), 1,
            )
        else:
            self.assertIsInstance(results[0], ValidationError)
            self.assertEqual(attempt.state, ExecutionAttempt.State.LEASE_EXPIRED)
            self.assertEqual(attempt.execution.state, ResearchExecution.State.QUEUED)
            self.assertEqual(
                ExecutionAttempt.objects.filter(
                    execution=attempt.execution,
                    state=ExecutionAttempt.State.QUEUED,
                ).count(), 1,
            )

    def test_cancellation_racing_with_finish_has_one_terminal_outcome(self):
        from rest_framework.exceptions import ValidationError

        attempt = self.create_queued_execution()
        credential = self.credentials[0]
        claim = claim_next_attempt(credential)
        start_attempt(credential, attempt.pk, claim["lease_token"])

        def finish():
            return finish_attempt(
                credential, attempt.pk, claim["lease_token"],
                outcome="succeeded", output_manifest={"artifacts": []},
            )

        def cancel():
            return request_cancel(attempt.execution_id, self.user)

        results = self.run_concurrently([finish, cancel])
        attempt.refresh_from_db()
        attempt.execution.refresh_from_db()

        if attempt.state == ExecutionAttempt.State.SUCCEEDED:
            self.assertFalse(isinstance(results[0], Exception))
            self.assertIsInstance(results[1], ValidationError)
            self.assertEqual(attempt.execution.state, ResearchExecution.State.SUCCEEDED)
        else:
            self.assertIsInstance(results[0], ValidationError)
            self.assertFalse(isinstance(results[1], Exception))
            # A cancellation request marks the execution CANCELLING. The
            # running attempt remains RUNNING until the executor acknowledges.
            self.assertEqual(attempt.state, ExecutionAttempt.State.RUNNING)
            self.assertEqual(attempt.execution.state, ResearchExecution.State.CANCELLING)
            acknowledge_cancel(credential, attempt.pk, claim["lease_token"])
            attempt.refresh_from_db()
            attempt.execution.refresh_from_db()
            self.assertEqual(attempt.state, ExecutionAttempt.State.CANCELLED)
            self.assertEqual(attempt.execution.state, ResearchExecution.State.CANCELLED)
