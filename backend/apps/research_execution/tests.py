from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
import uuid

from rest_framework.test import APIClient

from apps.authn.services import create_api_key
from apps.organizations.models import Membership, Organization
from apps.projects.models import ResearchProject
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
        manifest = {"schema_version": "sdix.research-manifest.v1", "project": {"id": str(self.project.pk)}}
        self.snapshot = ReproducibilitySnapshot.objects.create(
            project=self.project, sequence=1, manifest=manifest,
            manifest_sha256=ReproducibilitySnapshot.digest_manifest(manifest), created_by=self.user,
        )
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
