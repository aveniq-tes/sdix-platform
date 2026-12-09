import json
import uuid
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core import serializers
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import (
    DatabaseError,
    IntegrityError,
    close_old_connections,
    connection,
    transaction,
)
from django.test import TestCase, TransactionTestCase
import threading
from time import monotonic
import unittest
from rest_framework.test import APIClient

from apps.organizations.models import Membership, Organization
from apps.datasets.models import Dataset, DatasetVersion
from apps.evidence.models import EvidenceItem
from apps.audit.models import AuditEvent
from apps.audit.services import record_event as persist_audit_event
from . import models as policy_models
from . import services as policy_services
from .models import (
    AccessGrant,
    GrantEvent,
    GrantLifecycleManager,
    GrantLifecycleQuerySet,
    PolicyDecision,
    PolicyChangeSimulation,
)
from .services import (
    change_grant_lifecycle,
    create_grant,
    evaluate_access,
)

User = get_user_model()


def _start_competing_operation(operation):
    worker = {
        "ready": threading.Event(),
        "finished": threading.Event(),
        "pid": None,
        "error": None,
    }

    def run():
        close_old_connections()
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                worker["pid"] = cursor.fetchone()[0]
            worker["ready"].set()
            operation()
        except BaseException as exc:
            worker["error"] = exc
        finally:
            worker["finished"].set()
            close_old_connections()

    worker["thread"] = threading.Thread(target=run)
    worker["thread"].start()
    return worker


def _assert_waiting_on_postgres_lock(test_case, worker, blocker_pid, timeout=5):
    test_case.assertTrue(worker["ready"].wait(timeout), "Worker did not establish its PostgreSQL connection.")
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        if worker["finished"].is_set():
            test_case.fail("Competing operation completed instead of waiting on the expected lock.")
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT wait_event_type, pg_blocking_pids(pid) "
                "FROM pg_stat_activity WHERE pid = %s",
                [worker["pid"]],
            )
            activity = cursor.fetchone()
        if activity and activity[0] == "Lock" and blocker_pid in activity[1]:
            return
        threading.Event().wait(0.01)
    test_case.fail("PostgreSQL did not report the competing operation blocked by the expected backend.")


def _join_competing_operation(test_case, worker, timeout=5):
    worker["thread"].join(timeout=timeout)
    test_case.assertFalse(worker["thread"].is_alive(), "Competing database operation did not finish in time.")


class PolicyEngineAPITests(TestCase):
    def setUp(self):
        cache.clear()
        self.owner = User.objects.create_user(username="policy-owner", password="Strong-password-123")
        self.admin = User.objects.create_user(username="policy-admin", password="Strong-password-123")
        self.external = User.objects.create_user(username="grantee", password="Strong-password-123")
        self.org = Organization.objects.create(name="Grant owner org", slug="grant-owner")
        self.external_org = Organization.objects.create(name="Grantee org", slug="grantee-org")
        Membership.objects.create(organization=self.org, user=self.owner, role="owner")
        Membership.objects.create(organization=self.org, user=self.admin, role="admin")
        Membership.objects.create(organization=self.external_org, user=self.external, role="member")
        self.dataset = Dataset.objects.create(organization=self.org, name="Train dataset", created_by=self.owner)
        self.version = DatasetVersion.objects.create(
            dataset=self.dataset, version_number=1, created_by=self.owner, label="v1"
        )
        self.client = APIClient()
        self.client.force_authenticate(self.owner)

    def policy(self, action, purpose, version=None):
        body = {"action": action, "purpose": purpose}
        if version:
            body["dataset_version"] = str(version.pk)
        return self.client.post(
            f"/api/v1/datasets/{self.dataset.pk}/policy-checks/",
            body,
            format="json",
        )

    def test_decisions_pin_the_active_policy_revision(self):
        decision = evaluate_access(
            actor=self.owner,
            dataset=self.dataset,
            action="model.train",
            purpose="model_training",
            dataset_version=self.version,
        )

        self.assertEqual(decision.policy_version, policy_services.POLICY_VERSION)
        self.assertFalse(decision.allowed)

    def simulate(self, subject_user, action="model.train", purpose="model_training", version=None):
        body = {
            "subject_user": str(subject_user.pk),
            "action": action,
            "purpose": purpose,
        }
        if version:
            body["dataset_version"] = str(version.pk)
        return self.client.post(
            f"/api/v1/datasets/{self.dataset.pk}/policy-simulations/",
            body,
            format="json",
        )

    def create_grant(self, version=None):
        evidence = EvidenceItem.objects.create(
            organization=self.org,
            dataset=self.dataset,
            kind="agreement_reference",
            title="Training agreement",
            description="Evidence reference",
            created_by=self.owner,
        )
        body = {
            "dataset": str(self.dataset.pk),
            "subject_organization": str(self.external_org.pk),
            "action": "model.train",
            "purpose": "model_training",
            "basis": "Contractual training permission",
            "evidence_item": str(evidence.pk),
        }
        if version:
            body["dataset_version"] = str(version.pk)
        response = self.client.post(
            f"/api/v1/organizations/{self.org.pk}/grants/",
            body,
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        return response.data["id"]

    def approve(self, grant_id):
        self.client.force_authenticate(self.admin)
        response = self.client.post(
            f"/api/v1/grants/{grant_id}/events/",
            {"event_type": "approved", "reason": "Independent grant review"},
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        self.client.force_authenticate(self.owner)

    def test_sensitive_action_default_denied(self):
        self.client.force_authenticate(self.external)
        response = self.policy("model.train", "model_training")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data["allowed"])
        self.assertEqual(response.data["reason_code"], "matching_active_grant_required")
        self.assertTrue(response.data["explanation"])

    def test_external_session_user_gets_only_audited_policy_decision(self):
        self.client.force_authenticate(self.external)
        decision_count = PolicyDecision.objects.count()
        audit_count = AuditEvent.objects.filter(event_type="policy.decision").count()

        response = self.client.post(
            f"/api/v1/datasets/{self.dataset.pk}/policy-checks/",
            {
                "action": "model.train",
                "purpose": "model_training",
                "dataset_version": str(self.version.pk),
            },
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data["allowed"])
        self.assertIsNone(response.data["matched_grant_id"])
        self.assertNotIn("dataset", response.data)
        self.assertNotIn("dataset_id", response.data)
        self.assertEqual(PolicyDecision.objects.count(), decision_count + 1)
        self.assertEqual(
            AuditEvent.objects.filter(event_type="policy.decision").count(),
            audit_count + 1,
        )

    def test_policy_decision_rolls_back_if_audit_event_persistence_fails(self):
        before = PolicyDecision.objects.count()
        with patch("apps.policy.services.record_event", side_effect=RuntimeError("audit unavailable")):
            with self.assertRaisesRegex(RuntimeError, "audit unavailable"):
                evaluate_access(
                    actor=self.owner,
                    dataset=self.dataset,
                    action="model.train",
                    purpose="model_training",
                    dataset_version=self.version,
                )

        self.assertEqual(PolicyDecision.objects.count(), before)

    def test_multiple_active_grants_and_revocation_moves_final_selection(self):
        evidence = EvidenceItem.objects.create(
            organization=self.org,
            dataset=self.dataset,
            dataset_version=self.version,
            kind="agreement_reference",
            title="Selection evidence",
            created_by=self.owner,
        )
        first = create_grant(
            organization=self.org,
            actor=self.owner,
            dataset=self.dataset,
            dataset_version=self.version,
            subject_user=self.external,
            action="model.train",
            purpose="model_training",
            basis="First matching grant",
            evidence_item=evidence,
        )
        second = create_grant(
            organization=self.org,
            actor=self.owner,
            dataset=self.dataset,
            dataset_version=self.version,
            subject_user=self.external,
            action="model.train",
            purpose="model_training",
            basis="Second matching grant",
            evidence_item=evidence,
        )
        for grant in (first, second):
            change_grant_lifecycle(
                grant=grant,
                event_type=GrantEvent.EventType.APPROVED,
                actor=self.admin,
                reason="Independent approval",
            )

        initial = evaluate_access(
            actor=self.external,
            dataset=self.dataset,
            action="model.train",
            purpose="model_training",
            dataset_version=self.version,
        )
        self.assertTrue(initial.allowed)
        self.assertIn(initial.matched_grant_id, {first.pk, second.pk})

        change_grant_lifecycle(
            grant=initial.matched_grant,
            event_type=GrantEvent.EventType.REVOKED,
            actor=self.admin,
            reason="Withdraw one of two matching grants",
        )
        remaining = first if initial.matched_grant_id == second.pk else second
        reselected = evaluate_access(
            actor=self.external,
            dataset=self.dataset,
            action="model.train",
            purpose="model_training",
            dataset_version=self.version,
        )
        self.assertTrue(reselected.allowed)
        self.assertEqual(reselected.matched_grant_id, remaining.pk)

        change_grant_lifecycle(
            grant=remaining,
            event_type=GrantEvent.EventType.REVOKED,
            actor=self.admin,
            reason="Withdraw final matching grant",
        )
        denied = evaluate_access(
            actor=self.external,
            dataset=self.dataset,
            action="model.train",
            purpose="model_training",
            dataset_version=self.version,
        )
        self.assertFalse(denied.allowed)
        self.assertIsNone(denied.matched_grant_id)

    def test_grant_scope_lock_key_is_stable_and_scoped(self):
        from .locking import grant_scope_lock_id

        base = dict(
            organization_id=self.org.pk,
            dataset_id=self.dataset.pk,
            action="model.train",
            purpose="model_training",
        )
        self.assertEqual(grant_scope_lock_id(**base), grant_scope_lock_id(**base))
        self.assertNotEqual(
            grant_scope_lock_id(**base),
            grant_scope_lock_id(**{**base, "purpose": "research_analysis"}),
        )
        self.assertNotEqual(
            grant_scope_lock_id(**base),
            grant_scope_lock_id(**{**base, "action": "dataset.transform"}),
        )

    def test_grant_evidence_must_match_dataset_and_version_scope(self):
        other_dataset = Dataset.objects.create(
            organization=self.org,
            name="Different dataset",
            created_by=self.owner,
        )
        other_evidence = EvidenceItem.objects.create(
            organization=self.org,
            dataset=other_dataset,
            kind="agreement_reference",
            title="Wrong dataset evidence",
            created_by=self.owner,
        )
        version_evidence = EvidenceItem.objects.create(
            organization=self.org,
            dataset=self.dataset,
            dataset_version=self.version,
            kind="agreement_reference",
            title="Version-specific evidence",
            created_by=self.owner,
        )
        base = {
            "dataset": str(self.dataset.pk),
            "subject_organization": str(self.external_org.pk),
            "action": "model.train",
            "purpose": "model_training",
            "basis": "Documented authorization",
        }

        wrong_dataset = self.client.post(
            f"/api/v1/organizations/{self.org.pk}/grants/",
            {**base, "evidence_item": str(other_evidence.pk)},
            format="json",
        )
        self.assertEqual(wrong_dataset.status_code, 400)
        self.assertIn("evidence_item", wrong_dataset.data)

        version_mismatch = self.client.post(
            f"/api/v1/organizations/{self.org.pk}/grants/",
            {**base, "evidence_item": str(version_evidence.pk)},
            format="json",
        )
        self.assertEqual(version_mismatch.status_code, 400)
        self.assertIn("evidence_item", version_mismatch.data)

        exact_scope = self.client.post(
            f"/api/v1/organizations/{self.org.pk}/grants/",
            {
                **base,
                "dataset_version": str(self.version.pk),
                "evidence_item": str(version_evidence.pk),
            },
            format="json",
        )
        self.assertEqual(exact_scope.status_code, 201)

    def test_active_grant_allows_exact_action_and_purpose(self):
        grant_id = self.create_grant()
        self.approve(grant_id)
        self.client.force_authenticate(self.external)
        allowed = self.policy("model.train", "model_training")
        wrong_purpose = self.policy("model.train", "research_analysis")
        self.assertTrue(allowed.data["allowed"])
        self.assertFalse(wrong_purpose.data["allowed"])

    def test_version_scoped_grant_does_not_cover_other_version(self):
        grant_id = self.create_grant(self.version)
        self.approve(grant_id)
        v2 = DatasetVersion.objects.create(
            dataset=self.dataset, version_number=2, created_by=self.owner, label="v2"
        )
        self.client.force_authenticate(self.external)
        exact = self.policy("model.train", "model_training", self.version)
        other = self.policy("model.train", "model_training", v2)
        self.assertTrue(exact.data["allowed"])
        self.assertFalse(other.data["allowed"])

    def test_revocation_removes_access(self):
        grant_id = self.create_grant()
        self.approve(grant_id)
        self.client.force_authenticate(self.admin)
        revoke = self.client.post(
            f"/api/v1/grants/{grant_id}/events/",
            {"event_type": "revoked", "reason": "Permission withdrawn"},
            format="json",
        )
        self.assertEqual(revoke.status_code, 201)
        self.client.force_authenticate(self.external)
        result = self.policy("model.train", "model_training")
        self.assertFalse(result.data["allowed"])

    def test_grantor_cannot_approve_own_grant(self):
        grant_id = self.create_grant()
        response = self.client.post(
            f"/api/v1/grants/{grant_id}/events/",
            {"event_type": "approved", "reason": "Self approval"},
            format="json",
        )
        self.assertEqual(response.status_code, 400)

    def test_high_impact_grant_requires_evidence(self):
        grant = create_grant(
            organization=self.org,
            actor=self.owner,
            dataset=self.dataset,
            subject_organization=self.external_org,
            action="model.train",
            purpose="model_training",
            basis="Access permission",
        )
        self.client.force_authenticate(self.admin)
        response = self.client.post(
            f"/api/v1/grants/{grant.pk}/events/",
            {"event_type": "approved", "reason": "Approval without evidence"},
            format="json",
        )
        self.assertEqual(response.status_code, 400)

    def test_baseline_member_role_check(self):
        self.client.force_authenticate(self.owner)
        result = self.policy("dataset.metadata.read", "research_analysis")
        self.assertTrue(result.data["allowed"])
        auditor = User.objects.create_user(username="policy-auditor", password="Strong-password-123")
        Membership.objects.create(organization=self.org, user=auditor, role="auditor")
        self.client.force_authenticate(auditor)
        upload = self.policy("dataset.upload", "internal_quality_review")
        audit = self.policy("audit.read", "internal_quality_review")
        self.assertFalse(upload.data["allowed"])
        self.assertTrue(audit.data["allowed"])

    def test_policy_simulation_is_dry_run_and_explains_missing_grant(self):
        decisions_before = PolicyDecision.objects.count()
        response = self.simulate(self.external)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data["allowed"])
        self.assertTrue(response.data["dry_run"])
        self.assertFalse(response.data["decision_will_be_recorded"])
        self.assertEqual(PolicyDecision.objects.count(), decisions_before)
        self.assertTrue(response.data["checks"])
        self.assertEqual(response.data["candidate_grants"], [])
        self.assertIn("No grant", response.data["explanation"])

    def test_policy_simulation_explains_approved_grant_without_creating_decision(self):
        grant_id = self.create_grant()
        self.approve(grant_id)
        decisions_before = PolicyDecision.objects.count()
        response = self.simulate(self.external)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data["allowed"])
        self.assertEqual(PolicyDecision.objects.count(), decisions_before)
        self.assertEqual(len(response.data["candidate_grants"]), 1)
        self.assertTrue(response.data["candidate_grants"][0]["eligible"])
        self.assertEqual(response.data["candidate_grants"][0]["lifecycle_status"], "active")

    def test_policy_simulation_reports_wrong_version_scope(self):
        grant_id = self.create_grant(self.version)
        self.approve(grant_id)
        v2 = DatasetVersion.objects.create(
            dataset=self.dataset, version_number=2, created_by=self.owner, label="v2"
        )
        response = self.simulate(self.external, version=v2)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data["allowed"])
        candidate = response.data["candidate_grants"][0]
        self.assertIn("version_scope_mismatch", candidate["blocked_by"])

    def test_policy_simulation_is_admin_only(self):
        self.client.force_authenticate(self.external)
        response = self.simulate(self.external)
        self.assertEqual(response.status_code, 404)

    def test_old_valid_grant_is_not_hidden_by_diagnostic_limit(self):
        grant_id = self.create_grant()
        self.approve(grant_id)

        # Add more than the diagnostic display limit of newer, non-matching grants.
        # The real authorization result must still find the older matching grant.
        for index in range(101):
            create_grant(
                organization=self.org,
                actor=self.owner,
                dataset=self.dataset,
                subject_user=self.owner,
                action="model.train",
                purpose="model_training",
                basis=f"Non-matching grant {index}",
            )

        response = self.simulate(self.external)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data["allowed"])
        self.assertTrue(response.data["candidate_grants_truncated"])
        self.assertGreater(response.data["candidate_grant_count"], 100)
        self.assertTrue(
            any(item["grant_id"] == grant_id for item in response.data["candidate_grants"])
        )


    def test_policy_change_simulation_detail_requires_owner_or_admin(self):
        evidence = EvidenceItem.objects.create(
            organization=self.org,
            dataset=self.dataset,
            kind="agreement_reference",
            title="Policy change evidence",
            description="Evidence reference",
            created_by=self.owner,
        )
        created = self.client.post(
            f"/api/v1/organizations/{self.org.pk}/policy-change-simulations/",
            {
                "operation": "grant",
                "dataset": str(self.dataset.pk),
                "subject_user": str(self.external.pk),
                "action": "model.train",
                "purpose": "model_training",
                "evidence_item": str(evidence.pk),
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201)
        detail_url = f"/api/v1/policy-change-simulations/{created.data['id']}/"

        member = User.objects.create_user(username="policy-change-member", password="Strong-password-123")
        auditor = User.objects.create_user(username="policy-change-auditor", password="Strong-password-123")
        Membership.objects.create(organization=self.org, user=member, role=Membership.Role.MEMBER)
        Membership.objects.create(organization=self.org, user=auditor, role=Membership.Role.AUDITOR)

        for restricted_user in (member, auditor):
            with self.subTest(role=restricted_user.username):
                self.client.force_authenticate(restricted_user)
                response = self.client.get(detail_url)
                self.assertEqual(response.status_code, 404)

        for privileged_user in (self.owner, self.admin):
            with self.subTest(role=privileged_user.username):
                self.client.force_authenticate(privileged_user)
                response = self.client.get(detail_url)
                self.assertEqual(response.status_code, 200)


class PolicyGrantOrmMutationBoundaryTests(TestCase):
    """Regression tests for the P2 bulk-ORM serialization bypass."""

    def setUp(self):
        self.owner = User.objects.create_user(
            username="boundary-owner", password="Strong-password-123"
        )
        self.approver = User.objects.create_user(
            username="boundary-approver", password="Strong-password-123"
        )
        self.subject = User.objects.create_user(
            username="boundary-subject", password="Strong-password-123"
        )
        self.org = Organization.objects.create(
            name="Boundary org", slug="boundary-org"
        )
        Membership.objects.create(
            organization=self.org, user=self.owner, role=Membership.Role.OWNER
        )
        Membership.objects.create(
            organization=self.org, user=self.approver, role=Membership.Role.ADMIN
        )
        Membership.objects.create(
            organization=self.org, user=self.subject, role=Membership.Role.MEMBER
        )
        self.dataset = Dataset.objects.create(
            organization=self.org, name="Boundary dataset", created_by=self.owner
        )
        self.version = DatasetVersion.objects.create(
            dataset=self.dataset, version_number=1, created_by=self.owner
        )
        self.evidence = EvidenceItem.objects.create(
            organization=self.org,
            dataset=self.dataset,
            dataset_version=self.version,
            kind="agreement_reference",
            title="Boundary evidence",
            created_by=self.owner,
        )

    def make_grant(self, *, basis="Boundary grant"):
        return create_grant(
            organization=self.org,
            actor=self.owner,
            dataset=self.dataset,
            dataset_version=self.version,
            subject_user=self.subject,
            action=AccessGrant.Action.TRAIN,
            purpose=AccessGrant.Purpose.TRAINING,
            basis=basis,
            evidence_item=self.evidence,
        )

    def make_active_grant(self):
        grant = self.make_grant()
        change_grant_lifecycle(
            grant=grant,
            event_type=GrantEvent.EventType.APPROVED,
            actor=self.approver,
            reason="Boundary approval",
        )
        grant.refresh_from_db()
        return grant

    def make_missing_audit_actor(self):
        highest_user_id = (
            User.objects.order_by("-pk")
            .values_list("pk", flat=True)
            .first()
            or 0
        )

        missing_actor = User(pk=highest_user_id + 1_000_000)

        self.assertFalse(
            User.objects.filter(pk=missing_actor.pk).exists()
        )

        return missing_actor
    def grant_fields(self, **overrides):
        fields = {
            "organization": self.org,
            "dataset": self.dataset,
            "dataset_version": self.version,
            "subject_user": self.subject,
            "action": AccessGrant.Action.TRAIN,
            "purpose": AccessGrant.Purpose.TRAINING,
            "basis": "Attempted bulk grant",
            "evidence_item": self.evidence,
            "grantor": self.owner,
        }
        fields.update(overrides)
        return fields

    def test_queryset_update_cannot_change_grant_scope(self):
        grant = self.make_active_grant()

        with self.assertRaisesRegex(ValidationError, "QuerySet.update"):
            AccessGrant.objects.filter(pk=grant.pk).update(
                action=AccessGrant.Action.EVALUATE
            )

        grant.refresh_from_db()
        self.assertEqual(grant.action, AccessGrant.Action.TRAIN)
        self.assertEqual(grant.lifecycle_status, "active")

    def test_queryset_update_cannot_change_selection_timestamp(self):
        grant = self.make_active_grant()

        with self.assertRaisesRegex(ValidationError, "QuerySet.update"):
            AccessGrant.objects.filter(pk=grant.pk).update(
                created_at=grant.created_at
            )

        grant.refresh_from_db()
        self.assertEqual(grant.lifecycle_status, "active")

    def test_queryset_update_cannot_rewrite_lifecycle_history(self):
        grant = self.make_active_grant()

        with self.assertRaisesRegex(ValidationError, "QuerySet.update"):
            GrantEvent.objects.filter(grant=grant).update(
                event_type=GrantEvent.EventType.REVOKED
            )

        grant.refresh_from_db()
        self.assertEqual(grant.lifecycle_status, "active")

    def test_bulk_create_cannot_insert_grants(self):
        before = AccessGrant.objects.count()

        with self.assertRaisesRegex(ValidationError, "bulk_create"):
            AccessGrant.objects.bulk_create(
                [AccessGrant(**self.grant_fields())]
            )

        self.assertEqual(AccessGrant.objects.count(), before)

    def test_bulk_create_cannot_insert_lifecycle_events(self):
        grant = self.make_grant()
        before = GrantEvent.objects.count()

        with self.assertRaisesRegex(ValidationError, "bulk_create"):
            GrantEvent.objects.bulk_create(
                [
                    GrantEvent(
                        grant=grant,
                        event_type=GrantEvent.EventType.APPROVED,
                        actor=self.approver,
                        reason="Bulk approval",
                    )
                ]
            )
        with self.assertRaisesRegex(ValidationError, "bulk_create"):
            grant.events.bulk_create(
                [
                    GrantEvent(
                        grant=grant,
                        event_type=GrantEvent.EventType.APPROVED,
                        actor=self.approver,
                        reason="Reverse manager bulk approval",
                    )
                ]
            )

        self.assertEqual(GrantEvent.objects.count(), before)
        self.assertEqual(grant.lifecycle_status, "pending")

    def test_bulk_update_cannot_change_grant_scope(self):
        grant = self.make_active_grant()
        changed = AccessGrant.objects.get(pk=grant.pk)
        changed.action = AccessGrant.Action.EVALUATE

        with self.assertRaisesRegex(ValidationError, "bulk_update"):
            AccessGrant.objects.bulk_update([changed], ["action"])

        grant.refresh_from_db()
        self.assertEqual(grant.action, AccessGrant.Action.TRAIN)

    def test_bulk_update_cannot_change_event_type(self):
        grant = self.make_active_grant()
        event = GrantEvent.objects.get(grant=grant)
        event.event_type = GrantEvent.EventType.REVOKED

        with self.assertRaisesRegex(ValidationError, "bulk_update"):
            GrantEvent.objects.bulk_update([event], ["event_type"])

        grant.refresh_from_db()
        self.assertEqual(grant.lifecycle_status, "active")

    def test_queryset_delete_cannot_remove_grants_or_history(self):
        grant = self.make_active_grant()

        with self.assertRaisesRegex(ValidationError, "cannot be deleted"):
            AccessGrant.objects.filter(pk=grant.pk).delete()
        with self.assertRaisesRegex(ValidationError, "cannot be deleted"):
            GrantEvent.objects.filter(grant=grant).delete()

        self.assertTrue(AccessGrant.objects.filter(pk=grant.pk).exists())
        self.assertTrue(GrantEvent.objects.filter(grant=grant).exists())

    def test_base_managers_use_unfiltered_protected_querysets(self):
        grant = self.make_active_grant()
        event = GrantEvent.objects.get(grant=grant)

        for model, instance in ((AccessGrant, grant), (GrantEvent, event)):
            with self.subTest(model=model.__name__):
                manager = model._base_manager
                self.assertIsInstance(manager, GrantLifecycleManager)
                self.assertIsInstance(manager.get_queryset(), GrantLifecycleQuerySet)
                self.assertEqual(manager.get(pk=instance.pk).pk, instance.pk)

        self.assertEqual(event.grant.pk, grant.pk)
        self.assertEqual(grant.events.get(pk=event.pk).pk, event.pk)

    def test_base_managers_reject_all_bulk_mutation_paths(self):
        grant = self.make_active_grant()
        event = GrantEvent.objects.get(grant=grant)
        grant_count = AccessGrant._base_manager.count()
        event_count = GrantEvent._base_manager.count()

        with self.assertRaisesRegex(ValidationError, "QuerySet.update"):
            AccessGrant._base_manager.filter(pk=grant.pk).update(action=AccessGrant.Action.EVALUATE)
        with self.assertRaisesRegex(ValidationError, "bulk_create"):
            AccessGrant._base_manager.bulk_create([AccessGrant(**self.grant_fields())])
        changed_grant = AccessGrant._base_manager.get(pk=grant.pk)
        changed_grant.action = AccessGrant.Action.EVALUATE
        with self.assertRaisesRegex(ValidationError, "bulk_update"):
            AccessGrant._base_manager.bulk_update([changed_grant], ["action"])
        with self.assertRaisesRegex(ValidationError, "cannot be deleted"):
            AccessGrant._base_manager.filter(pk=grant.pk).delete()

        with self.assertRaisesRegex(ValidationError, "QuerySet.update"):
            GrantEvent._base_manager.filter(pk=event.pk).update(event_type=GrantEvent.EventType.REVOKED)
        with self.assertRaisesRegex(ValidationError, "bulk_create"):
            GrantEvent._base_manager.bulk_create([
                GrantEvent(
                    grant=grant,
                    event_type=GrantEvent.EventType.REVOKED,
                    actor=self.approver,
                    reason="Unsupported bulk event",
                )
            ])
        changed_event = GrantEvent._base_manager.get(pk=event.pk)
        changed_event.event_type = GrantEvent.EventType.REVOKED
        with self.assertRaisesRegex(ValidationError, "bulk_update"):
            GrantEvent._base_manager.bulk_update([changed_event], ["event_type"])
        with self.assertRaisesRegex(ValidationError, "cannot be deleted"):
            GrantEvent._base_manager.filter(pk=event.pk).delete()

        grant.refresh_from_db()
        self.assertEqual(grant.action, AccessGrant.Action.TRAIN)
        self.assertEqual(grant.lifecycle_status, "active")
        self.assertEqual(AccessGrant._base_manager.count(), grant_count)
        self.assertEqual(GrantEvent._base_manager.count(), event_count)
        self.assertEqual(GrantEvent._base_manager.get(pk=event.pk).event_type, GrantEvent.EventType.APPROVED)

    def test_reverse_event_manager_rejects_mutations_and_preserves_reads(self):
        grant = self.make_active_grant()
        event = grant.events.get()

        with self.assertRaisesRegex(ValidationError, "change_grant_lifecycle"):
            grant.events.create(
                event_type=GrantEvent.EventType.REVOKED,
                actor=self.approver,
                reason="Unsupported reverse manager create",
            )
        with self.assertRaisesRegex(ValidationError, "QuerySet.update"):
            grant.events.filter(pk=event.pk).update(event_type=GrantEvent.EventType.REVOKED)
        with self.assertRaisesRegex(ValidationError, "bulk_create"):
            grant.events.bulk_create([
                GrantEvent(
                    event_type=GrantEvent.EventType.REVOKED,
                    actor=self.approver,
                    reason="Unsupported reverse bulk event",
                )
            ])
        changed_event = grant.events.get(pk=event.pk)
        changed_event.event_type = GrantEvent.EventType.REVOKED
        with self.assertRaisesRegex(ValidationError, "bulk_update"):
            grant.events.bulk_update([changed_event], ["event_type"])
        with self.assertRaisesRegex(ValidationError, "cannot be deleted"):
            grant.events.filter(pk=event.pk).delete()

        self.assertEqual(grant.events.get(pk=event.pk).event_type, GrantEvent.EventType.APPROVED)

    def test_supported_creation_acquires_scope_lock_and_records_audit(self):
        audit_count = AuditEvent.objects.count()
        with patch("apps.policy.services.acquire_grant_scope_lock") as lock:
            grant = create_grant(
                organization=self.org,
                actor=self.owner,
                dataset=self.dataset,
                dataset_version=self.version,
                subject_user=self.subject,
                action=AccessGrant.Action.TRAIN,
                purpose=AccessGrant.Purpose.TRAINING,
                basis="Service-created grant",
                evidence_item=self.evidence,
            )

        lock.assert_called_once_with(
            organization_id=self.org.pk,
            dataset_id=self.dataset.pk,
            action=AccessGrant.Action.TRAIN,
            purpose=AccessGrant.Purpose.TRAINING,
        )
        self.assertEqual(grant.lifecycle_status, "pending")
        audit = AuditEvent.objects.get(event_type="grant.created", target_id=str(grant.pk))
        self.assertEqual(audit.actor_id, self.owner.pk)
        self.assertEqual(AuditEvent.objects.count(), audit_count + 1)

    def test_supported_lifecycle_acquires_scope_lock_and_records_audit(self):
        grant = self.make_grant()
        audit_count = AuditEvent.objects.count()

        with patch("apps.policy.services.acquire_grant_scope_lock") as lock:
            event = change_grant_lifecycle(
                grant=grant,
                event_type=GrantEvent.EventType.APPROVED,
                actor=self.approver,
                reason="Service approval",
            )

        lock.assert_called_once_with(
            organization_id=self.org.pk,
            dataset_id=self.dataset.pk,
            action=AccessGrant.Action.TRAIN,
            purpose=AccessGrant.Purpose.TRAINING,
        )
        self.assertEqual(event.event_type, GrantEvent.EventType.APPROVED)
        grant.refresh_from_db()
        self.assertEqual(grant.lifecycle_status, "active")
        audit = AuditEvent.objects.get(event_type="grant.approved", target_id=str(event.pk))
        self.assertEqual(audit.actor_id, self.approver.pk)
        self.assertEqual(AuditEvent.objects.count(), audit_count + 1)

    @unittest.skipUnless(
        connection.vendor == "postgresql",
        "Requires PostgreSQL foreign-key enforcement.",
    )
    def test_grant_creation_rolls_back_when_database_rejects_audit_actor(self):
        grant_count = AccessGrant.objects.count()
        audit_count = AuditEvent.objects.count()
        missing_actor = self.make_missing_audit_actor()

        def persist_audit_with_missing_actor(**kwargs):
            return persist_audit_event(
                **{
                    **kwargs,
                    "actor": missing_actor,
                }
            )

        with patch(
            "apps.policy.services.record_event",
            side_effect=persist_audit_with_missing_actor,
        ):
            with self.assertRaises(IntegrityError):
                with transaction.atomic():
                    with connection.cursor() as cursor:
                        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
                    self.make_grant(basis="Database audit failure")

        self.assertEqual(AccessGrant.objects.count(), grant_count)
        self.assertEqual(AuditEvent.objects.count(), audit_count)

    @unittest.skipUnless(
        connection.vendor == "postgresql",
        "Requires PostgreSQL foreign-key enforcement.",
    )
    def test_lifecycle_rolls_back_when_database_rejects_audit_actor(self):
        grant = self.make_grant()

        audit_count = AuditEvent.objects.count()
        grant_event_count = GrantEvent.objects.filter(grant=grant).count()

        missing_actor = self.make_missing_audit_actor()

        def persist_audit_with_missing_actor(**kwargs):
            return persist_audit_event(
                **{
                    **kwargs,
                    "actor": missing_actor,
                }
            )

        with patch(
            "apps.policy.services.record_event",
            side_effect=persist_audit_with_missing_actor,
        ):
            with self.assertRaises(IntegrityError):
                with transaction.atomic():
                    with connection.cursor() as cursor:
                        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
                    change_grant_lifecycle(
                        grant=grant,
                        event_type=GrantEvent.EventType.APPROVED,
                        actor=self.approver,
                        reason="Database audit failure",
                    )

        grant.refresh_from_db()

        self.assertEqual(grant.lifecycle_status, "pending")
        self.assertEqual(
            GrantEvent.objects.filter(grant=grant).count(),
            grant_event_count,
        )
        self.assertEqual(AuditEvent.objects.count(), audit_count)
    def test_direct_grant_create_is_rejected_without_audit(self):
        grant_count = AccessGrant.objects.count()
        audit_count = AuditEvent.objects.count()

        with self.assertRaisesRegex(ValidationError, "create_grant"):
            AccessGrant.objects.create(**self.grant_fields())
        direct_grant = AccessGrant(**self.grant_fields())
        with self.assertRaisesRegex(ValidationError, "create_grant"):
            direct_grant.save()

        self.assertEqual(AccessGrant.objects.count(), grant_count)
        self.assertEqual(AuditEvent.objects.count(), audit_count)

    def test_direct_lifecycle_event_create_is_rejected_without_audit(self):
        grant = self.make_grant()
        event_count = GrantEvent.objects.count()
        audit_count = AuditEvent.objects.count()

        with self.assertRaisesRegex(ValidationError, "change_grant_lifecycle"):
            GrantEvent.objects.create(
                grant=grant,
                event_type=GrantEvent.EventType.APPROVED,
                actor=self.approver,
                reason="Unsupported direct approval",
            )
        direct_event = GrantEvent(
            grant=grant,
            event_type=GrantEvent.EventType.APPROVED,
            actor=self.approver,
            reason="Unsupported direct approval",
        )
        with self.assertRaisesRegex(ValidationError, "change_grant_lifecycle"):
            direct_event.save()

        self.assertEqual(GrantEvent.objects.count(), event_count)
        self.assertEqual(AuditEvent.objects.count(), audit_count)
        self.assertEqual(grant.lifecycle_status, "pending")

    def test_service_name_strings_and_direct_base_saves_cannot_authorize_persistence(self):
        grant_count = AccessGrant.objects.count()
        grant = AccessGrant(**self.grant_fields())
        with self.assertRaisesRegex(ValidationError, "audited.*create_grant"):
            grant.save(_policy_persistence_capability="create_grant")
        with self.assertRaisesRegex(ValidationError, "audited.*create_grant"):
            AccessGrant(**self.grant_fields()).save_base()

        saved_grant = self.make_grant()
        event = GrantEvent(
            grant=saved_grant,
            event_type=GrantEvent.EventType.APPROVED,
            actor=self.approver,
            reason="Unsupported direct approval",
        )
        with self.assertRaisesRegex(ValidationError, "audited.*change_grant_lifecycle"):
            event.save(_policy_persistence_capability="change_grant_lifecycle")
        with self.assertRaisesRegex(ValidationError, "audited.*change_grant_lifecycle"):
            GrantEvent(
                grant=saved_grant,
                event_type=GrantEvent.EventType.APPROVED,
                actor=self.approver,
                reason="Unsupported direct approval",
            ).save_base()

        self.assertFalse(hasattr(policy_models, "_grant_mutation_service_context"))
        self.assertEqual(AccessGrant.objects.count(), grant_count + 1)
        self.assertFalse(GrantEvent.objects.filter(grant=saved_grant).exists())

    def test_old_capability_issuer_import_path_is_unavailable(self):
        with self.assertRaises(ImportError):
            exec(
                "from apps.policy.services import _issue_grant_persistence_capability",
                {},
                {},
            )
        for stale_name in (
            "_issue_grant_persistence_capability",
            "_GRANT_PERSISTENCE_CAPABILITIES",
            "_GRANT_PERSISTENCE_REGISTRY",
            "_GRANT_PERSISTENCE_REGISTRY_LOCK",
            "_discard_grant_persistence_authorization",
        ):
            with self.subTest(stale_name=stale_name):
                self.assertFalse(hasattr(policy_services, stale_name))

    def test_no_public_service_api_mints_grant_persistence_capabilities(self):
        public_names = [
            name
            for name in dir(policy_services)
            if not name.startswith("_")
            and callable(getattr(policy_services, name))
        ]
        dangerous = [
            name
            for name in public_names
            if "capability" in name.lower() or "issue" in name.lower() or "mint" in name.lower()
        ]
        self.assertEqual(dangerous, [])
        # Public service functions must not return a token that authorizes persistence.
        # Only the audited operations should persist records.
        for name in public_names:
            self.assertNotIn(
                name,
                {"issue_grant_persistence_capability", "mint_grant_persistence_capability"},
            )

    def test_capability_cannot_be_used_for_other_model_or_object(self):
        captured = {}

        real_save_base = AccessGrant.save_base

        def capture_grant(self, *args, **kwargs):
            captured["grant"] = self
            captured["grant_capability"] = self.__dict__.get("_policy_persistence_capability")
            return real_save_base(self, *args, **kwargs)

        with patch.object(AccessGrant, "save_base", capture_grant):
            self.make_grant()

        token = captured["grant_capability"]
        self.assertIsNotNone(token)

        # Wrong model, same token shape cannot be replayed.
        wrong_model_event = GrantEvent(
            grant=captured["grant"],
            event_type=GrantEvent.EventType.APPROVED,
            actor=self.approver,
            reason="Wrong-model replay",
        )
        with self.assertRaisesRegex(ValidationError, "audited.*change_grant_lifecycle"):
            wrong_model_event.save(_policy_persistence_capability=token)

        # Wrong object of the same model cannot be authorized by a captured token.
        other_grant = AccessGrant(**self.grant_fields(basis="Other grant"))
        with self.assertRaisesRegex(ValidationError, "audited.*create_grant"):
            other_grant.save(_policy_persistence_capability=token)

        # A token captured for one grant cannot authorize a different event.
        captured_event = {}
        real_event_save_base = GrantEvent.save_base

        def capture_event(self, *args, **kwargs):
            captured_event["event"] = self
            captured_event["capability"] = self.__dict__.get("_policy_persistence_capability")
            return real_event_save_base(self, *args, **kwargs)

        approved_grant = self.make_grant(basis="Approved grant")
        with patch.object(GrantEvent, "save_base", capture_event):
            change_grant_lifecycle(
                grant=approved_grant,
                event_type=GrantEvent.EventType.APPROVED,
                actor=self.approver,
                reason="Captured event",
            )

        other_event = GrantEvent(
            grant=approved_grant,
            event_type=GrantEvent.EventType.REVOKED,
            actor=self.approver,
            reason="Wrong-object replay",
        )
        with self.assertRaisesRegex(ValidationError, "audited.*change_grant_lifecycle"):
            other_event.save(_policy_persistence_capability=captured_event["capability"])

        self.assertFalse(GrantEvent.objects.filter(reason="Wrong-model replay").exists())
        self.assertFalse(GrantEvent.objects.filter(reason="Wrong-object replay").exists())

    def test_captured_capability_cannot_be_reused_after_successful_persistence(self):
        captured = {}
        real_save_base = AccessGrant.save_base

        def capture(self, *args, **kwargs):
            captured["capability"] = self.__dict__.get("_policy_persistence_capability")
            return real_save_base(self, *args, **kwargs)

        with patch.object(AccessGrant, "save_base", capture):
            grant = self.make_grant(basis="Original grant")

        replay = AccessGrant(**self.grant_fields(basis="Replay grant"))
        with self.assertRaisesRegex(ValidationError, "audited.*create_grant"):
            replay.save(_policy_persistence_capability=captured["capability"])

        self.assertTrue(AccessGrant.objects.filter(pk=grant.pk).exists())
        self.assertFalse(AccessGrant.objects.filter(basis="Replay grant").exists())

    def test_nested_service_operations_do_not_authorize_unrelated_writes(self):
        captured = {}
        real_save_base = GrantEvent.save_base

        def capture(self, *args, **kwargs):
            captured.setdefault("capabilities", []).append(
                self.__dict__.get("_policy_persistence_capability")
            )
            return real_save_base(self, *args, **kwargs)

        grant = self.make_grant()
        with patch.object(GrantEvent, "save_base", capture):
            with transaction.atomic():
                change_grant_lifecycle(
                    grant=grant,
                    event_type=GrantEvent.EventType.APPROVED,
                    actor=self.approver,
                    reason="Nested approval",
                )
                unrelated = GrantEvent(
                    grant=grant,
                    event_type=GrantEvent.EventType.REVOKED,
                    actor=self.approver,
                    reason="Unrelated nested write",
                )
                with self.assertRaisesRegex(ValidationError, "audited.*change_grant_lifecycle"):
                    unrelated.save(_policy_persistence_capability=captured["capabilities"][0])

        grant.refresh_from_db()
        self.assertEqual(grant.lifecycle_status, "active")
        self.assertFalse(GrantEvent.objects.filter(reason="Unrelated nested write").exists())

    def test_raw_base_saves_and_fixture_deserialization_are_rejected(self):
        grant = self.make_grant()
        event = change_grant_lifecycle(
            grant=grant,
            event_type=GrantEvent.EventType.APPROVED,
            actor=self.approver,
            reason="Fixture source event",
        )
        before_grants = AccessGrant.objects.count()
        before_events = GrantEvent.objects.count()

        for instance in (
            AccessGrant(**self.grant_fields()),
            GrantEvent(
                grant=grant,
                event_type=GrantEvent.EventType.APPROVED,
                actor=self.approver,
                reason="Raw event",
            ),
        ):
            with self.subTest(model=type(instance).__name__):
                with self.assertRaisesRegex(ValidationError, "Raw fixture persistence"):
                    instance.save_base(raw=True)

        for instance in (grant, event):
            fixture = json.loads(serializers.serialize("json", [instance]))
            fixture[0]["pk"] = str(uuid.uuid4())
            deserialized = next(serializers.deserialize("json", json.dumps(fixture)))
            with self.subTest(model=type(instance).__name__):
                with self.assertRaisesRegex(ValidationError, "Raw fixture persistence"):
                    deserialized.save()

        self.assertEqual(AccessGrant.objects.count(), before_grants)
        self.assertEqual(GrantEvent.objects.count(), before_events)

    def test_unrelated_application_fixture_deserialization_still_works(self):
        organization = Organization.objects.create(
            name="Fixture source organization", slug="fixture-source-organization"
        )
        organization.name = "Loaded organization fixture"
        fixture = serializers.serialize("json", [organization])

        deserialized = next(serializers.deserialize("json", fixture))
        deserialized.save()

        organization.refresh_from_db()
        self.assertEqual(organization.name, "Loaded organization fixture")

    def test_capability_is_consumed_inside_nested_service_transactions(self):
        with transaction.atomic():
            grant = self.make_grant()
            event = change_grant_lifecycle(
                grant=grant,
                event_type=GrantEvent.EventType.APPROVED,
                actor=self.approver,
                reason="Nested service approval",
            )

        self.assertNotIn("_policy_persistence_capability", grant.__dict__)
        self.assertNotIn("_policy_persistence_capability", event.__dict__)
        with self.assertRaisesRegex(ValidationError, "audited.*create_grant"):
            AccessGrant(**self.grant_fields()).save()
        with self.assertRaisesRegex(ValidationError, "audited.*change_grant_lifecycle"):
            GrantEvent(
                grant=grant,
                event_type=GrantEvent.EventType.REVOKED,
                actor=self.approver,
                reason="Unsupported direct revocation",
            ).save()

    def test_persistence_capability_is_removed_when_model_save_raises(self):
        persisted_instances = []
        captured_tokens = []

        def fail_save_base(instance, *args, **kwargs):
            persisted_instances.append(instance)
            captured_tokens.append(instance.__dict__.get("_policy_persistence_capability"))
            raise RuntimeError("database write failed")

        with patch.object(AccessGrant, "save_base", fail_save_base):
            with self.assertRaisesRegex(RuntimeError, "database write failed"):
                self.make_grant()

        grant = persisted_instances.pop()
        token = captured_tokens.pop()
        self.assertNotIn("_policy_persistence_capability", grant.__dict__)
        with self.assertRaisesRegex(ValidationError, "audited.*create_grant"):
            grant.save()
        with self.assertRaisesRegex(ValidationError, "audited.*create_grant"):
            AccessGrant(**self.grant_fields(basis="Replay after failure")).save(
                _policy_persistence_capability=token
            )

        existing_grant = self.make_grant()
        with patch.object(GrantEvent, "save_base", fail_save_base):
            with self.assertRaisesRegex(RuntimeError, "database write failed"):
                change_grant_lifecycle(
                    grant=existing_grant,
                    event_type=GrantEvent.EventType.APPROVED,
                    actor=self.approver,
                    reason="Failed persistence",
                )

        event = persisted_instances.pop()
        token = captured_tokens.pop()
        self.assertNotIn("_policy_persistence_capability", event.__dict__)
        with self.assertRaisesRegex(ValidationError, "audited.*change_grant_lifecycle"):
            event.save()
        with self.assertRaisesRegex(ValidationError, "audited.*change_grant_lifecycle"):
            GrantEvent(
                grant=existing_grant,
                event_type=GrantEvent.EventType.APPROVED,
                actor=self.approver,
                reason="Replay after failed event persistence",
            ).save(_policy_persistence_capability=token)

    def test_grant_creation_rolls_back_when_audit_fails(self):
        before = AccessGrant.objects.count()
        audit_before = AuditEvent.objects.count()

        with patch(
            "apps.policy.services.record_event",
            side_effect=RuntimeError("audit unavailable"),
        ):
            with self.assertRaisesRegex(RuntimeError, "audit unavailable"):
                create_grant(
                    organization=self.org,
                    actor=self.owner,
                    dataset=self.dataset,
                    dataset_version=self.version,
                    subject_user=self.subject,
                    action=AccessGrant.Action.TRAIN,
                    purpose=AccessGrant.Purpose.TRAINING,
                    basis="Rolled back grant",
                    evidence_item=self.evidence,
                )

        self.assertEqual(AccessGrant.objects.count(), before)
        self.assertEqual(AuditEvent.objects.count(), audit_before)

    def test_lifecycle_mutation_rolls_back_when_audit_fails(self):
        grant = self.make_grant()
        before = GrantEvent.objects.count()
        audit_before = AuditEvent.objects.count()

        with patch(
            "apps.policy.services.record_event",
            side_effect=RuntimeError("audit unavailable"),
        ):
            with self.assertRaisesRegex(RuntimeError, "audit unavailable"):
                change_grant_lifecycle(
                    grant=grant,
                    event_type=GrantEvent.EventType.APPROVED,
                    actor=self.approver,
                    reason="Rolled back approval",
                )

        self.assertEqual(GrantEvent.objects.count(), before)
        self.assertEqual(AuditEvent.objects.count(), audit_before)
        grant.refresh_from_db()
        self.assertEqual(grant.lifecycle_status, "pending")


class PolicyTenantSecurityTests(TestCase):
    def setUp(self):
        from apps.authn.services import create_api_key

        cache.clear()
        self.user = User.objects.create_user(
            username="policy-multi-org",
            password="Strong-password-123",
        )
        self.subject = User.objects.create_user(
            username="policy-external-subject",
            password="Strong-password-123",
        )

        self.org_a = Organization.objects.create(
            name="Policy Alpha",
            slug="policy-alpha",
        )
        self.org_b = Organization.objects.create(
            name="Policy Beta",
            slug="policy-beta",
        )

        Membership.objects.create(
            organization=self.org_a,
            user=self.user,
            role=Membership.Role.OWNER,
        )
        Membership.objects.create(
            organization=self.org_b,
            user=self.user,
            role=Membership.Role.OWNER,
        )

        self.dataset_b = Dataset.objects.create(
            organization=self.org_b,
            name="Beta private dataset",
            created_by=self.user,
        )

        self.grant_b = create_grant(
            organization=self.org_b,
            actor=self.user,
            dataset=self.dataset_b,
            subject_user=self.subject,
            action="model.train",
            purpose="model_training",
            basis="Beta organization grant",
        )

        _, token = create_api_key(
            organization=self.org_a,
            user=self.user,
            name="Policy Alpha API Key",
            scopes=[
                "grants.read",
                "grants.manage",
                "policy.check",
                "policy.simulate",
                "policy.change.read",
                "policy.change.simulate",
            ],
        )

        self.client = APIClient()
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {token}"
        )

    def test_api_key_cannot_list_foreign_organization_grants(self):
        response = self.client.get(
            f"/api/v1/organizations/{self.org_b.pk}/grants/"
        )
        self.assertEqual(response.status_code, 404)

    def test_api_key_cannot_read_foreign_grant_events(self):
        response = self.client.get(
            f"/api/v1/grants/{self.grant_b.pk}/events/"
        )
        self.assertEqual(response.status_code, 404)

    def test_api_key_cannot_check_policy_for_foreign_dataset(self):
        response = self.client.post(
            f"/api/v1/datasets/{self.dataset_b.pk}/policy-checks/",
            {
                "action": "model.train",
                "purpose": "model_training",
            },
            format="json",
        )
        self.assertEqual(response.status_code, 404)

    def test_api_key_cannot_simulate_policy_for_foreign_dataset(self):
        response = self.client.post(
            f"/api/v1/datasets/{self.dataset_b.pk}/policy-simulations/",
            {
                "subject_user": str(self.subject.pk),
                "action": "model.train",
                "purpose": "model_training",
            },
            format="json",
        )
        self.assertEqual(response.status_code, 404)


@unittest.skipUnless(connection.vendor == "postgresql", "PostgreSQL row-lock concurrency regression")
class PolicyGrantRevocationConcurrencyTests(TransactionTestCase):
    reset_sequences = True

    def test_evaluation_holds_grant_row_until_evaluation_transaction_commits(self):
        owner = User.objects.create_user(username="pg-policy-owner", password="Strong-password-123")
        approver = User.objects.create_user(username="pg-policy-approver", password="Strong-password-123")
        subject = User.objects.create_user(username="pg-policy-subject", password="Strong-password-123")
        org = Organization.objects.create(name="PostgreSQL Policy Org", slug="pg-policy-org")
        Membership.objects.create(organization=org, user=owner, role=Membership.Role.OWNER)
        Membership.objects.create(organization=org, user=approver, role=Membership.Role.ADMIN)
        Membership.objects.create(organization=org, user=subject, role=Membership.Role.MEMBER)
        dataset = Dataset.objects.create(organization=org, name="PG Dataset", created_by=owner)
        version = DatasetVersion.objects.create(dataset=dataset, version_number=1, created_by=owner)
        evidence = EvidenceItem.objects.create(
            organization=org,
            dataset=dataset,
            dataset_version=version,
            kind="agreement_reference",
            title="PG policy evidence",
            created_by=owner,
        )
        grant = create_grant(
            organization=org,
            actor=owner,
            dataset=dataset,
            dataset_version=version,
            subject_user=subject,
            action="model.train",
            purpose="model_training",
            basis="PostgreSQL concurrency test",
            evidence_item=evidence,
        )
        change_grant_lifecycle(
            grant=grant,
            event_type=GrantEvent.EventType.APPROVED,
            actor=approver,
            reason="Approved",
        )

        def revoke():
            with transaction.atomic():
                change_grant_lifecycle(
                    grant=grant,
                    event_type=GrantEvent.EventType.REVOKED,
                    actor=approver,
                    reason="Concurrent revoke",
                )

        worker = None
        try:
            with transaction.atomic():
                decision = evaluate_access(
                    actor=subject,
                    dataset=dataset,
                    action="model.train",
                    purpose="model_training",
                    dataset_version=version,
                )
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_backend_pid()")
                    blocker_pid = cursor.fetchone()[0]
                worker = _start_competing_operation(revoke)
                _assert_waiting_on_postgres_lock(self, worker, blocker_pid)
        finally:
            if worker:
                _join_competing_operation(self, worker)

        self.assertIsNone(worker["error"])
        self.assertTrue(decision.allowed)
        grant.refresh_from_db()
        self.assertEqual(grant.lifecycle_status, "revoked")

@unittest.skipUnless(connection.vendor == "postgresql", "PostgreSQL advisory-lock concurrency regression")
class PolicyGrantScopeSerializationConcurrencyTests(TransactionTestCase):
    reset_sequences = True

    def _fixture(self, suffix):
        owner = User.objects.create_user(username=f"pg-serial-owner-{suffix}", password="Strong-password-123")
        approver = User.objects.create_user(username=f"pg-serial-approver-{suffix}", password="Strong-password-123")
        subject = User.objects.create_user(username=f"pg-serial-subject-{suffix}", password="Strong-password-123")
        org = Organization.objects.create(name=f"PG Serialization {suffix}", slug=f"pg-serial-{suffix}")
        Membership.objects.create(organization=org, user=owner, role=Membership.Role.OWNER)
        Membership.objects.create(organization=org, user=approver, role=Membership.Role.ADMIN)
        Membership.objects.create(organization=org, user=subject, role=Membership.Role.MEMBER)
        dataset = Dataset.objects.create(organization=org, name=f"PG Serialization Dataset {suffix}", created_by=owner)
        version = DatasetVersion.objects.create(dataset=dataset, version_number=1, created_by=owner)
        evidence = EvidenceItem.objects.create(
            organization=org,
            dataset=dataset,
            dataset_version=version,
            kind="agreement_reference",
            title=f"PG serialization evidence {suffix}",
            created_by=owner,
        )
        return owner, approver, subject, org, dataset, version, evidence

    def _grant(self, *, owner, subject, org, dataset, version, evidence, basis):
        return create_grant(
            organization=org,
            actor=owner,
            dataset=dataset,
            dataset_version=version,
            subject_user=subject,
            action="model.train",
            purpose="model_training",
            basis=basis,
            evidence_item=evidence,
        )

    def test_scope_lock_blocks_concurrent_revocation_of_selected_grant(self):
        owner, approver, subject, org, dataset, version, evidence = self._fixture("revoke")
        grant = self._grant(
            owner=owner, subject=subject, org=org, dataset=dataset,
            version=version, evidence=evidence, basis="Selected grant",
        )
        change_grant_lifecycle(
            grant=grant, event_type=GrantEvent.EventType.APPROVED,
            actor=approver, reason="Approved",
        )
        def revoke():
            with transaction.atomic():
                change_grant_lifecycle(
                    grant=grant, event_type=GrantEvent.EventType.REVOKED,
                    actor=approver, reason="Concurrent revocation",
                )

        worker = None
        try:
            with transaction.atomic():
                decision = evaluate_access(
                    actor=subject, dataset=dataset, action="model.train",
                    purpose="model_training", dataset_version=version,
                )
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_backend_pid()")
                    blocker_pid = cursor.fetchone()[0]
                worker = _start_competing_operation(revoke)
                _assert_waiting_on_postgres_lock(self, worker, blocker_pid)
        finally:
            if worker:
                _join_competing_operation(self, worker)

        self.assertIsNone(worker["error"])
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.matched_grant_id, grant.pk)
        grant.refresh_from_db()
        self.assertEqual(grant.lifecycle_status, "revoked")

    def test_scope_lock_prevents_newly_matching_grant_from_changing_selection(self):
        owner, approver, subject, org, dataset, version, evidence = self._fixture("approve")
        selected = self._grant(
            owner=owner, subject=subject, org=org, dataset=dataset,
            version=version, evidence=evidence, basis="Initially selected grant",
        )
        change_grant_lifecycle(
            grant=selected, event_type=GrantEvent.EventType.APPROVED,
            actor=approver, reason="Approved before evaluation",
        )
        newly_matching = self._grant(
            owner=owner, subject=subject, org=org, dataset=dataset,
            version=version, evidence=evidence, basis="Newly matching pending grant",
        )
        def approve_new_grant():
            with transaction.atomic():
                change_grant_lifecycle(
                    grant=newly_matching, event_type=GrantEvent.EventType.APPROVED,
                    actor=approver, reason="Concurrent approval",
                )

        worker = None
        try:
            with transaction.atomic():
                decision = evaluate_access(
                    actor=subject, dataset=dataset, action="model.train",
                    purpose="model_training", dataset_version=version,
                )
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_backend_pid()")
                    blocker_pid = cursor.fetchone()[0]
                worker = _start_competing_operation(approve_new_grant)
                _assert_waiting_on_postgres_lock(self, worker, blocker_pid)
        finally:
            if worker:
                _join_competing_operation(self, worker)

        self.assertIsNone(worker["error"])
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.matched_grant_id, selected.pk)
        self.assertEqual(newly_matching.lifecycle_status, "active")

        later = evaluate_access(
            actor=subject, dataset=dataset, action="model.train",
            purpose="model_training", dataset_version=version,
        )
        self.assertTrue(later.allowed)
        self.assertEqual(later.matched_grant_id, newly_matching.pk)

    def test_scope_lock_releases_on_evaluation_rollback_without_decision_or_audit(self):
        owner, approver, subject, org, dataset, version, evidence = self._fixture("rollback")
        grant = self._grant(
            owner=owner, subject=subject, org=org, dataset=dataset,
            version=version, evidence=evidence, basis="Rollback grant",
        )
        change_grant_lifecycle(
            grant=grant, event_type=GrantEvent.EventType.APPROVED,
            actor=approver, reason="Approved",
        )
        def revoke():
            with transaction.atomic():
                change_grant_lifecycle(
                    grant=grant, event_type=GrantEvent.EventType.REVOKED,
                    actor=approver, reason="After failed evaluation",
                )

        worker = None
        try:
            with self.assertRaisesRegex(RuntimeError, "abort evaluation"):
                with transaction.atomic():
                    evaluate_access(
                        actor=subject, dataset=dataset, action="model.train",
                        purpose="model_training", dataset_version=version,
                    )
                    with connection.cursor() as cursor:
                        cursor.execute("SELECT pg_backend_pid()")
                        blocker_pid = cursor.fetchone()[0]
                    worker = _start_competing_operation(revoke)
                    _assert_waiting_on_postgres_lock(self, worker, blocker_pid)
                    raise RuntimeError("abort evaluation")
        finally:
            if worker:
                _join_competing_operation(self, worker)

        self.assertIsNone(worker["error"])
        self.assertFalse(PolicyDecision.objects.filter(subject=subject).exists())
        grant.refresh_from_db()
        self.assertEqual(grant.lifecycle_status, "revoked")

    def test_scope_lock_serializes_concurrent_grant_creation_and_approval(self):
        owner, approver, subject, org, dataset, version, evidence = self._fixture("create")
        baseline = self._grant(
            owner=owner, subject=subject, org=org, dataset=dataset,
            version=version, evidence=evidence, basis="Existing active grant",
        )
        change_grant_lifecycle(
            grant=baseline, event_type=GrantEvent.EventType.APPROVED,
            actor=approver, reason="Existing approval",
        )
        def create_and_approve():
            with transaction.atomic():
                created = self._grant(
                    owner=owner, subject=subject, org=org, dataset=dataset,
                    version=version, evidence=evidence, basis="Concurrently created grant",
                )
                change_grant_lifecycle(
                    grant=created,
                    event_type=GrantEvent.EventType.APPROVED,
                    actor=approver,
                    reason="Concurrent approval of newly created grant",
                )

        worker = None
        try:
            with transaction.atomic():
                decision = evaluate_access(
                    actor=subject, dataset=dataset, action="model.train",
                    purpose="model_training", dataset_version=version,
                )
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_backend_pid()")
                    blocker_pid = cursor.fetchone()[0]
                worker = _start_competing_operation(create_and_approve)
                _assert_waiting_on_postgres_lock(self, worker, blocker_pid)
        finally:
            if worker:
                _join_competing_operation(self, worker)

        self.assertIsNone(worker["error"])
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.matched_grant_id, baseline.pk)

        later = evaluate_access(
            actor=subject, dataset=dataset, action="model.train",
            purpose="model_training", dataset_version=version,
        )
        self.assertTrue(later.allowed)
        self.assertNotEqual(later.matched_grant_id, baseline.pk)

    def test_scope_lock_serializes_concurrent_lifecycle_changes(self):
        from .locking import acquire_grant_scope_lock

        owner, approver, subject, org, dataset, version, evidence = self._fixture("lifecycle")
        grant = self._grant(
            owner=owner, subject=subject, org=org, dataset=dataset,
            version=version, evidence=evidence, basis="Concurrent lifecycle grant",
        )

        def mutate(event_type, reason):
            return lambda: change_grant_lifecycle(
                grant=grant,
                event_type=event_type,
                actor=approver,
                reason=reason,
            )

        workers = []
        try:
            with transaction.atomic():
                acquire_grant_scope_lock(
                    organization_id=org.pk,
                    dataset_id=dataset.pk,
                    action=grant.action,
                    purpose=grant.purpose,
                )
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_backend_pid()")
                    blocker_pid = cursor.fetchone()[0]
                workers = [
                    _start_competing_operation(
                        mutate(GrantEvent.EventType.APPROVED, "Concurrent approval")
                    ),
                    _start_competing_operation(
                        mutate(GrantEvent.EventType.REJECTED, "Concurrent rejection")
                    ),
                ]
                for worker in workers:
                    _assert_waiting_on_postgres_lock(self, worker, blocker_pid)
        finally:
            for worker in workers:
                _join_competing_operation(self, worker)

        successful = [worker for worker in workers if worker["error"] is None]
        rejected = [worker for worker in workers if worker["error"] is not None]
        self.assertEqual(len(successful), 1)
        self.assertEqual(len(rejected), 1)
        self.assertIsInstance(rejected[0]["error"], ValidationError)
        grant.refresh_from_db()
        self.assertIn(grant.lifecycle_status, {"active", "rejected"})
        self.assertEqual(grant.events.count(), 1)
        self.assertEqual(
            AuditEvent.objects.filter(
                event_type__in=["grant.approved", "grant.rejected"],
                organization=org,
            ).count(),
            1,
        )


@unittest.skipUnless(
    connection.vendor == "postgresql",
    "PostgreSQL policy history trigger regression",
)
class PolicyHistoryDatabaseGuardTests(TransactionTestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="pg-history-owner")
        self.approver = User.objects.create_user(username="pg-history-approver")
        self.subject = User.objects.create_user(username="pg-history-subject")
        self.org = Organization.objects.create(
            name="Policy history org", slug="policy-history-org"
        )
        Membership.objects.create(
            organization=self.org, user=self.owner, role=Membership.Role.OWNER
        )
        Membership.objects.create(
            organization=self.org, user=self.approver, role=Membership.Role.ADMIN
        )
        Membership.objects.create(
            organization=self.org, user=self.subject, role=Membership.Role.MEMBER
        )
        self.dataset = Dataset.objects.create(
            organization=self.org, name="Policy history dataset", created_by=self.owner
        )
        self.version = DatasetVersion.objects.create(
            dataset=self.dataset, version_number=1, created_by=self.owner
        )
        evidence = EvidenceItem.objects.create(
            organization=self.org,
            dataset=self.dataset,
            dataset_version=self.version,
            kind="agreement_reference",
            title="Policy history evidence",
            created_by=self.owner,
        )
        self.grant = create_grant(
            organization=self.org,
            actor=self.owner,
            dataset=self.dataset,
            dataset_version=self.version,
            subject_user=self.subject,
            action="model.train",
            purpose="model_training",
            basis="Policy history test",
            evidence_item=evidence,
        )
        self.grant_event = change_grant_lifecycle(
            grant=self.grant,
            event_type=GrantEvent.EventType.APPROVED,
            actor=self.approver,
            reason="Approved for immutable-history test",
        )
        self.decision = evaluate_access(
            actor=self.subject,
            dataset=self.dataset,
            action="model.train",
            purpose="model_training",
            dataset_version=self.version,
        )
        self.simulation = PolicyChangeSimulation.objects.create(
            organization=self.org,
            dataset=self.dataset,
            requested_by=self.owner,
            operation=PolicyChangeSimulation.Operation.REVOKE,
            target_grant=self.grant,
            action="model.train",
            purpose="model_training",
            snapshot={"summary": {"access_removed": 1}},
        )

    def test_direct_sql_cannot_mutate_grants_or_policy_history(self):
        statements = (
            (
                "UPDATE policy_accessgrant SET basis = %s WHERE id = %s",
                ["tampered", self.grant.pk],
            ),
            (
                "UPDATE policy_grantevent SET reason = %s WHERE id = %s",
                ["tampered", self.grant_event.pk],
            ),
            (
                "UPDATE policy_policydecision SET explanation = %s WHERE id = %s",
                ["tampered", self.decision.pk],
            ),
            (
                "UPDATE policy_policychangesimulation "
                "SET snapshot = %s::jsonb WHERE id = %s",
                [json.dumps({"tampered": True}), self.simulation.pk],
            ),
        )
        for sql, params in statements:
            with self.subTest(sql=sql), self.assertRaises(DatabaseError):
                with transaction.atomic():
                    with connection.cursor() as cursor:
                        cursor.execute(sql, params)

        self.grant.refresh_from_db()
        self.grant_event.refresh_from_db()
        self.decision.refresh_from_db()
        self.simulation.refresh_from_db()
        self.assertEqual(self.grant.basis, "Policy history test")
        self.assertEqual(self.grant_event.reason, "Approved for immutable-history test")
        self.assertNotEqual(self.decision.explanation, "tampered")
        self.assertEqual(self.simulation.snapshot, {"summary": {"access_removed": 1}})
