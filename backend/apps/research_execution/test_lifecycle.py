from datetime import timedelta

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from .tests import ExecutorClaimLeaseProtocolTests
from .models import ResearchExecution
from .attempt_models import ExecutionAttempt, ExecutionEvent
from .lifecycle_services import recover_expired_attempts


class ExecutionLifecycleTests(ExecutorClaimLeaseProtocolTests):
    def _claimed(self):
        execution = self.create_planned_execution()
        self.client.post(f"/api/v1/projects/{self.project.pk}/executions/{execution.pk}/queue/", {}, format="json")
        executor_client = APIClient()
        claim = executor_client.post("/api/v1/executor/claim/", {}, format="json", **self.executor_headers)
        return execution, executor_client, claim

    def test_start_and_success_finalize(self):
        execution, client, claim = self._claimed()
        attempt_id = claim.data["attempt_id"]
        token = claim.data["lease_token"]
        started = client.post(f"/api/v1/executor/attempts/{attempt_id}/start/", {"lease_token": token}, format="json", **self.executor_headers)
        self.assertEqual(started.status_code, 200)
        execution.refresh_from_db()
        self.assertEqual(execution.state, ResearchExecution.State.RUNNING)
        manifest = {"artifacts": [{"name": "result.csv", "media_type": "text/csv", "size_bytes": 20, "sha256": "a" * 64, "storage_key": "runs/output.csv"}]}
        finished = client.post(f"/api/v1/executor/attempts/{attempt_id}/finish/", {"lease_token": token, "outcome": "succeeded", "output_manifest": manifest}, format="json", **self.executor_headers)
        self.assertEqual(finished.status_code, 200)
        execution.refresh_from_db()
        attempt = ExecutionAttempt.objects.get(pk=attempt_id)
        self.assertEqual(execution.state, ResearchExecution.State.SUCCEEDED)
        self.assertEqual(attempt.state, ExecutionAttempt.State.SUCCEEDED)
        self.assertEqual(execution.output_manifest, manifest)
        self.assertEqual(ExecutionEvent.objects.filter(execution=execution, event_type="execution.succeeded").count(), 1)

    def test_completion_rejects_untrusted_manifest(self):
        execution, client, claim = self._claimed()
        attempt_id, token = claim.data["attempt_id"], claim.data["lease_token"]
        client.post(f"/api/v1/executor/attempts/{attempt_id}/start/", {"lease_token": token}, format="json", **self.executor_headers)
        bad = {"artifacts": [{"name": "x", "size_bytes": 1, "sha256": "a" * 64, "storage_key": "../escape"}]}
        response = client.post(f"/api/v1/executor/attempts/{attempt_id}/finish/", {"lease_token": token, "outcome": "succeeded", "output_manifest": bad}, format="json", **self.executor_headers)
        self.assertEqual(response.status_code, 400)
        execution.refresh_from_db()
        self.assertEqual(execution.state, ResearchExecution.State.RUNNING)

    def test_failure_records_controlled_code(self):
        execution, client, claim = self._claimed()
        attempt_id, token = claim.data["attempt_id"], claim.data["lease_token"]
        client.post(f"/api/v1/executor/attempts/{attempt_id}/start/", {"lease_token": token}, format="json", **self.executor_headers)
        response = client.post(f"/api/v1/executor/attempts/{attempt_id}/finish/", {"lease_token": token, "outcome": "failed", "error_code": "analysis_error"}, format="json", **self.executor_headers)
        self.assertEqual(response.status_code, 200)
        execution.refresh_from_db()
        self.assertEqual(execution.state, ResearchExecution.State.FAILED)
        self.assertEqual(execution.error_code, "analysis_error")

    def test_cancel_request_requires_executor_acknowledgement(self):
        execution, client, claim = self._claimed()
        attempt_id, token = claim.data["attempt_id"], claim.data["lease_token"]
        cancel_url = f"/api/v1/projects/{self.project.pk}/executions/{execution.pk}/cancel/"
        response = self.client.post(cancel_url, {}, format="json")
        self.assertEqual(response.status_code, 200)
        execution.refresh_from_db()
        self.assertEqual(execution.state, ResearchExecution.State.CANCELLING)
        attempt = ExecutionAttempt.objects.get(pk=attempt_id)
        self.assertEqual(attempt.state, ExecutionAttempt.State.CLAIMED)
        heartbeat = client.post(
            f"/api/v1/executor/attempts/{attempt_id}/heartbeat/",
            {"lease_token": token}, format="json", **self.executor_headers,
        )
        self.assertEqual(heartbeat.status_code, 200)
        self.assertTrue(heartbeat.data["cancel_requested"])
        self.assertEqual(heartbeat.data["execution_state"], ResearchExecution.State.CANCELLING)
        ack = client.post(f"/api/v1/executor/attempts/{attempt_id}/cancel-ack/", {"lease_token": token}, format="json", **self.executor_headers)
        self.assertEqual(ack.status_code, 200)
        execution.refresh_from_db()
        attempt.refresh_from_db()
        self.assertEqual(execution.state, ResearchExecution.State.CANCELLED)
        self.assertEqual(attempt.state, ExecutionAttempt.State.CANCELLED)

    def test_lease_expiry_creates_next_attempt_and_preserves_history(self):
        execution, client, claim = self._claimed()
        attempt = ExecutionAttempt.objects.get(pk=claim.data["attempt_id"])
        attempt.lease_expires_at = timezone.now() - timedelta(seconds=1)
        attempt.save(update_fields=["lease_expires_at"])
        recovered = recover_expired_attempts()
        self.assertEqual(len(recovered), 1)
        old_id, new_id = recovered[0]
        old = ExecutionAttempt.objects.get(pk=old_id)
        new = ExecutionAttempt.objects.get(pk=new_id)
        execution.refresh_from_db()
        self.assertEqual(old.state, ExecutionAttempt.State.LEASE_EXPIRED)
        self.assertEqual(new.attempt_number, 2)
        self.assertEqual(new.state, ExecutionAttempt.State.QUEUED)
        self.assertEqual(execution.state, ResearchExecution.State.QUEUED)

    def test_max_attempt_expiry_marks_execution_failed(self):
        execution, client, claim = self._claimed()
        attempt = ExecutionAttempt.objects.get(pk=claim.data["attempt_id"])
        attempt.lease_expires_at = timezone.now() - timedelta(seconds=1)
        attempt.save(update_fields=["lease_expires_at"])
        recovered = recover_expired_attempts(max_attempts=1)
        self.assertEqual(len(recovered), 1)
        execution.refresh_from_db()
        self.assertEqual(execution.state, ResearchExecution.State.FAILED)
        self.assertEqual(execution.error_code, "lease_expired_max_attempts")
