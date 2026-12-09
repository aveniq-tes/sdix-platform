from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
import uuid

from rest_framework.test import APIClient

from apps.authn.services import create_api_key
from apps.organizations.models import Membership, Organization
from apps.datasets.models import Dataset, DatasetVersion
from apps.evidence.models import EvidenceItem
from apps.policy.models import AccessGrant, GrantEvent
from apps.policy.services import change_grant_lifecycle, create_grant
from apps.projects.models import ProjectDataset, ResearchProject
from apps.research_activity.models import ReproducibilitySnapshot
from .models import ExecutionEnvironment, ResearchExecution

User = get_user_model()


class ResearchExecutionPlanningTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="execution-owner", password="Strong-test-password-123")
        self.org = Organization.objects.create(name="Execution Lab", slug="execution-lab")
        Membership.objects.create(organization=self.org, user=self.user, role=Membership.Role.OWNER)
        self.project = ResearchProject.objects.create(
            organization=self.org, title="Rainfall analysis", created_by=self.user,
        )
        dataset = Dataset.objects.create(
            organization=self.org, name="Rainfall dataset", created_by=self.user,
        )
        dataset_version = DatasetVersion.objects.create(
            dataset=dataset, version_number=1, label="v1", created_by=self.user,
        )
        ProjectDataset.objects.create(
            project=self.project,
            dataset_version=dataset_version,
            added_by=self.user,
            purpose="research_analysis",
        )
        manifest = {
            "schema_version": "sdix.research-manifest.v1",
            "project": {"id": str(self.project.pk)},
            "dataset_versions": [{"version_id": str(dataset_version.pk)}],
        }
        self.snapshot = ReproducibilitySnapshot.objects.create(
            project=self.project, sequence=1, manifest=manifest,
            manifest_sha256=ReproducibilitySnapshot.digest_manifest(manifest), created_by=self.user,
        )
        approver = User.objects.create_user(
            username="execution-grant-approver",
            password="Strong-password-123",
        )
        Membership.objects.create(
            organization=self.org, user=approver, role=Membership.Role.ADMIN,
        )
        evidence = EvidenceItem.objects.create(
            organization=self.org,
            dataset=dataset,
            dataset_version=dataset_version,
            kind=EvidenceItem.Kind.REVIEW_NOTE,
            title="Execution authorization evidence",
            created_by=approver,
        )
        grant = create_grant(
            organization=self.org,
            actor=self.user,
            dataset=dataset,
            dataset_version=dataset_version,
            subject_user=self.user,
            action="research.execute",
            purpose="research_analysis",
            basis="Independent approval for the test research execution.",
            evidence_item=evidence,
        )
        change_grant_lifecycle(
            grant=grant,
            event_type=GrantEvent.EventType.APPROVED,
            actor=approver,
            reason="Independent test approval",
        )
        self.research_grant = grant
        self.research_grant_approver = approver
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.environment_url = f"/api/v1/projects/{self.project.pk}/execution-environments/"
        self.execution_url = f"/api/v1/projects/{self.project.pk}/executions/"

    def test_create_environment_and_plan_execution_against_snapshot(self):
        environment = self.client.post(self.environment_url, {
            "name": "Python analysis",
            "version": 1,
            "description": "Pinned Python environment",
            "runtime": "python",
            "runtime_version": "3.12.8",
            "source_repository_url": "https://github.com/example/research-code",
            "source_revision": "a" * 40,
            "dependency_lock_sha256": "b" * 64,
            "dependencies": {"numpy": "2.1.3", "pandas": "2.2.3"},
            "hardware_profile": {"cpu_cores": 2, "memory_mb": 4096},
            "environment_variable_names": ["DATA_INPUT_PATH"],
        }, format="json")
        self.assertEqual(environment.status_code, 201)
        self.assertEqual(len(environment.data["profile_sha256"]), 64)
        execution = self.client.post(self.execution_url, {
            "snapshot_id": str(self.snapshot.pk),
            "environment_id": environment.data["id"],
            "entrypoint": "analysis/main.py",
            "parameters": {"seed": 42, "folds": 5},
        }, format="json")
        self.assertEqual(execution.status_code, 201)
        row = ResearchExecution.objects.get(pk=execution.data["id"])
        self.assertEqual(row.state, ResearchExecution.State.PLANNED)
        self.assertEqual(row.snapshot_sha256, self.snapshot.manifest_sha256)
        self.assertEqual(row.environment_sha256, row.environment.profile_sha256)
        self.assertEqual(row.environment.profile_sha256, row.environment.calculate_profile_sha256())
        self.assertEqual(row.parameters["seed"], 42)

    def test_container_environment_requires_immutable_digest(self):
        environment = ExecutionEnvironment(
            organization=self.org, name="Mutable container",
            runtime=ExecutionEnvironment.Runtime.CONTAINER, runtime_version="latest",
            container_image="python:latest", created_by=self.user,
        )
        with self.assertRaises(ValidationError):
            environment.save()

    def test_execution_inputs_cannot_be_changed(self):
        environment = ExecutionEnvironment.objects.create(
            organization=self.org, name="Python", runtime="python",
            runtime_version="3.12", created_by=self.user,
        )
        row = ResearchExecution.objects.create(
            project=self.project, snapshot=self.snapshot, environment=environment,
            snapshot_sha256=self.snapshot.manifest_sha256, entrypoint="run.py",
            parameters={"seed": 1}, requested_by=self.user,
        )
        row.parameters = {"seed": 2}
        with self.assertRaises(ValidationError):
            row.save()

    def test_execution_cannot_reference_another_projects_snapshot(self):
        other = ResearchProject.objects.create(
            organization=self.org, title="Other project", created_by=self.user,
        )
        environment = ExecutionEnvironment.objects.create(
            organization=self.org, name="Shared Python", runtime="python",
            runtime_version="3.12", created_by=self.user,
        )
        with self.assertRaises(ValidationError):
            ResearchExecution.objects.create(
                project=other, snapshot=self.snapshot, environment=environment,
                snapshot_sha256=self.snapshot.manifest_sha256, entrypoint="run.py",
                requested_by=self.user,
            )

    def test_execution_state_transition_is_controlled(self):
        environment = ExecutionEnvironment.objects.create(
            organization=self.org, name="Transition Python", runtime="python",
            runtime_version="3.12", created_by=self.user,
        )
        row = ResearchExecution.objects.create(
            project=self.project, snapshot=self.snapshot, environment=environment,
            snapshot_sha256=self.snapshot.manifest_sha256, entrypoint="run.py",
            requested_by=self.user,
        )
        row.state = ResearchExecution.State.RUNNING
        with self.assertRaises(ValidationError):
            row.save()

    def test_environment_profiles_allow_new_versions_but_not_duplicate_versions(self):
        first = ExecutionEnvironment.objects.create(
            organization=self.org, name="Reusable Python", version=1,
            runtime="python", runtime_version="3.12", created_by=self.user,
        )
        second = ExecutionEnvironment.objects.create(
            organization=self.org, name="Reusable Python", version=2,
            runtime="python", runtime_version="3.13", created_by=self.user,
        )
        self.assertNotEqual(first.pk, second.pk)
        duplicate = ExecutionEnvironment(
            organization=self.org, name="Reusable Python", version=2,
            runtime="python", runtime_version="3.13", created_by=self.user,
        )
        with self.assertRaises(ValidationError):
            duplicate.save()

    def test_auditor_can_read_but_cannot_create_environment_or_execution(self):
        auditor = User.objects.create_user(username="execution-auditor", password="Strong-test-password-123")
        Membership.objects.create(organization=self.org, user=auditor, role=Membership.Role.AUDITOR)
        self.client.force_authenticate(auditor)
        self.assertEqual(self.client.get(self.environment_url).status_code, 200)
        self.assertEqual(self.client.get(self.execution_url).status_code, 200)
        environment = self.client.post(self.environment_url, {
            "name": "Auditor attempt", "runtime": "python", "runtime_version": "3.12",
        }, format="json")
        self.assertEqual(environment.status_code, 403)
        plan = self.client.post(self.execution_url, {
            "snapshot_id": str(self.snapshot.pk), "environment_id": str(uuid.uuid4()),
            "entrypoint": "run.py", "parameters": {},
        }, format="json")
        self.assertEqual(plan.status_code, 403)

    def test_read_only_api_key_cannot_create_execution_resources(self):
        _, token = create_api_key(
            organization=self.org, user=self.user,
            name="execution read-only key", scopes=["projects.read"],
        )
        self.client.force_authenticate(None)
        headers = {"HTTP_AUTHORIZATION": f"Bearer {token}"}
        self.assertEqual(self.client.get(self.environment_url, **headers).status_code, 200)
        self.assertEqual(self.client.get(self.execution_url, **headers).status_code, 200)
        environment = self.client.post(self.environment_url, {
            "name": "API key write attempt", "runtime": "python", "runtime_version": "3.12",
        }, format="json", **headers)
        self.assertEqual(environment.status_code, 403)
        execution = self.client.post(self.execution_url, {
            "snapshot_id": str(self.snapshot.pk), "environment_id": str(uuid.uuid4()),
            "entrypoint": "run.py", "parameters": {},
        }, format="json", **headers)
        self.assertEqual(execution.status_code, 403)


class ExecutionQueueControlPlaneTests(ResearchExecutionPlanningTests):
    def create_planned_execution(self):
        env = ExecutionEnvironment.objects.create(
            organization=self.org, name="Queue Python", runtime="python",
            runtime_version="3.12", created_by=self.user,
        )
        return ResearchExecution.objects.create(
            project=self.project, snapshot=self.snapshot, environment=env,
            snapshot_sha256=self.snapshot.manifest_sha256, entrypoint="main.py",
            requested_by=self.user,
        )

    def test_queue_endpoint_creates_attempt_and_append_only_event_without_dispatch(self):
        from .models import ExecutionAttempt, ExecutionEvent
        execution = self.create_planned_execution()
        response = self.client.post(
            f"/api/v1/projects/{self.project.pk}/executions/{execution.pk}/queue/",
            {}, format="json",
        )
        self.assertEqual(response.status_code, 202)
        execution.refresh_from_db()
        attempt = ExecutionAttempt.objects.get(execution=execution)
        self.assertEqual(execution.state, ResearchExecution.State.QUEUED)
        self.assertEqual(attempt.state, ExecutionAttempt.State.QUEUED)
        self.assertEqual(attempt.snapshot_sha256, self.snapshot.manifest_sha256)
        self.assertEqual(attempt.environment_sha256, execution.environment.profile_sha256)
        self.assertEqual(response.data["dispatch_status"], "not_dispatched")
        self.assertEqual(ExecutionEvent.objects.filter(execution=execution, event_type="execution.queued").count(), 1)

    def test_queueing_twice_is_rejected_and_does_not_create_duplicate_attempts(self):
        from .models import ExecutionAttempt
        execution = self.create_planned_execution()
        url = f"/api/v1/projects/{self.project.pk}/executions/{execution.pk}/queue/"
        self.assertEqual(self.client.post(url, {}, format="json").status_code, 202)
        second = self.client.post(url, {}, format="json")
        self.assertEqual(second.status_code, 400)
        self.assertEqual(ExecutionAttempt.objects.filter(execution=execution).count(), 1)

    def test_queue_request_rejects_structurally_invalid_purpose_values(self):
        from .models import ExecutionAttempt

        execution = self.create_planned_execution()
        url = f"/api/v1/projects/{self.project.pk}/executions/{execution.pk}/queue/"

        for purpose in (["research_analysis"], {"value": "research_analysis"}, "unsupported"):
            with self.subTest(purpose=purpose):
                response = self.client.post(url, {"purpose": purpose}, format="json")
                self.assertEqual(response.status_code, 400)

        execution.refresh_from_db()
        self.assertEqual(execution.state, ResearchExecution.State.PLANNED)
        self.assertFalse(ExecutionAttempt.objects.filter(execution=execution).exists())

    def test_queue_and_attempt_roll_back_if_audit_event_persistence_fails(self):
        from .models import ExecutionAttempt, ExecutionEvent
        execution = self.create_planned_execution()
        url = f"/api/v1/projects/{self.project.pk}/executions/{execution.pk}/queue/"

        with patch(
            "apps.research_execution.queue_views.record_event",
            side_effect=RuntimeError("audit unavailable"),
        ) as audit_write:
            with self.assertRaisesRegex(RuntimeError, "audit unavailable"):
                self.client.post(url, {}, format="json")
            audit_write.assert_called_once()

        execution.refresh_from_db()
        self.assertEqual(execution.state, ResearchExecution.State.PLANNED)
        self.assertFalse(ExecutionAttempt.objects.filter(execution=execution).exists())
        self.assertFalse(ExecutionEvent.objects.filter(execution=execution).exists())

    def test_auditor_cannot_queue_execution(self):
        execution = self.create_planned_execution()
        auditor = User.objects.create_user(username="queue-auditor", password="Strong-test-password-123")
        Membership.objects.create(organization=self.org, user=auditor, role=Membership.Role.AUDITOR)
        self.client.force_authenticate(auditor)
        response = self.client.post(
            f"/api/v1/projects/{self.project.pk}/executions/{execution.pk}/queue/",
            {}, format="json",
        )
        self.assertEqual(response.status_code, 403)
        execution.refresh_from_db()
        self.assertEqual(execution.state, ResearchExecution.State.PLANNED)

    def test_revoked_research_grant_denies_queue_without_attempt(self):
        from apps.policy.models import GrantEvent
        from .models import ExecutionAttempt

        change_grant_lifecycle(
            grant=self.research_grant,
            event_type=GrantEvent.EventType.REVOKED,
            actor=self.research_grant_approver,
            reason="Revoked for test",
        )
        execution = self.create_planned_execution()
        response = self.client.post(
            f"/api/v1/projects/{self.project.pk}/executions/{execution.pk}/queue/",
            {"purpose": "research_analysis"},
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        execution.refresh_from_db()
        self.assertEqual(execution.state, ResearchExecution.State.PLANNED)
        self.assertFalse(ExecutionAttempt.objects.filter(execution=execution).exists())

    def test_claim_and_start_revalidate_authorization_and_lease(self):
        from .models import ExecutionAttempt
        from .services import (
            claim_research_execution_attempt,
            start_research_execution_attempt,
        )

        execution = self.create_planned_execution()
        queued, attempt = __import__(
            "apps.research_execution.services",
            fromlist=["queue_execution"],
        ).queue_execution(
            execution.pk,
            self.user,
            purpose="research_analysis",
        )
        claimed = claim_research_execution_attempt(
            attempt.pk,
            self.user,
            "research_analysis",
            "test-executor",
            "test-lease-token",
        )
        self.assertIsNotNone(claimed)
        self.assertEqual(claimed.state, ExecutionAttempt.State.CLAIMED)

        started = start_research_execution_attempt(
            attempt.pk,
            self.user,
            "research_analysis",
            "test-executor",
            "test-lease-token",
        )
        self.assertIsNotNone(started)
        self.assertEqual(started.state, ExecutionAttempt.State.RUNNING)

    def test_revocation_denies_future_attempt_revalidation(self):
        from apps.policy.models import GrantEvent
        from .models import ExecutionAttempt
        from .services import revalidate_research_execution_authorization

        execution = self.create_planned_execution()
        url = f"/api/v1/projects/{self.project.pk}/executions/{execution.pk}/queue/"
        response = self.client.post(url, {"purpose": "research_analysis"}, format="json")
        self.assertEqual(response.status_code, 202)
        attempt = ExecutionAttempt.objects.get(execution=execution)

        change_grant_lifecycle(
            grant=self.research_grant,
            event_type=GrantEvent.EventType.REVOKED,
            actor=self.research_grant_approver,
            reason="Revoked before dispatch",
        )
        decision = revalidate_research_execution_authorization(
            attempt.pk,
            self.user,
            "research_analysis",
        )
        self.assertIsNone(decision)

    def test_attempt_inputs_are_immutable_and_terminal_attempt_cannot_be_modified(self):
        from .models import ExecutionAttempt
        execution = self.create_planned_execution()
        attempt = ExecutionAttempt.objects.create(
            execution=execution, attempt_number=1,
            snapshot_sha256=execution.snapshot_sha256,
            environment_sha256=execution.environment_sha256,
        )
        attempt.executor_identity = "executor-01"
        attempt.save()
        attempt.state = ExecutionAttempt.State.CANCELLED
        attempt.save()
        attempt.error_code = "changed-after-terminal"
        with self.assertRaises(ValidationError):
            attempt.save()

    def test_execution_events_are_append_only(self):
        from .models import ExecutionEvent
        execution = self.create_planned_execution()
        event = ExecutionEvent.objects.create(
            execution=execution, event_type="execution.requested",
            actor_type="user", actor_identity=str(self.user.pk), metadata={},
        )
        event.event_type = "rewritten"
        with self.assertRaises(ValidationError):
            event.save()
