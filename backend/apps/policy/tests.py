from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from apps.organizations.models import Membership, Organization
from apps.datasets.models import Dataset, DatasetVersion
from apps.evidence.models import EvidenceItem
from .models import AccessGrant, PolicyDecision
from apps.audit.models import AuditEvent

User = get_user_model()


class PolicyEngineAPITests(TestCase):
    def setUp(self):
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

    def test_sensitive_action_default_denied_for_tenant_member(self):
        # Tenant members may evaluate policy even when no grant exists.
        self.client.force_authenticate(self.owner)
        response = self.policy("model.train", "model_training")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data["allowed"])
        self.assertEqual(response.data["reason_code"], "matching_active_grant_required")
        self.assertTrue(response.data["explanation"])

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
        grant = AccessGrant.objects.create(
            organization=self.org,
            dataset=self.dataset,
            subject_organization=self.external_org,
            action="model.train",
            purpose="model_training",
            basis="Access permission",
            grantor=self.owner,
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
            AccessGrant.objects.create(
                organization=self.org,
                dataset=self.dataset,
                subject_user=self.owner,
                action="model.train",
                purpose="model_training",
                basis=f"Non-matching grant {index}",
                grantor=self.owner,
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


class PolicyTenantSecurityTests(TestCase):
    def setUp(self):
        from apps.authn.services import create_api_key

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

        self.grant_b = AccessGrant.objects.create(
            organization=self.org_b,
            dataset=self.dataset_b,
            subject_user=self.subject,
            action="model.train",
            purpose="model_training",
            basis="Beta organization grant",
            grantor=self.user,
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

    def test_unrelated_authenticated_user_cannot_create_foreign_policy_decisions(self):
        outsider = User.objects.create_user(
            username="policy-unrelated-outsider",
            password="Strong-password-123",
        )
        unrelated_org = Organization.objects.create(
            name="Unrelated organization",
            slug="policy-unrelated-org",
        )
        Membership.objects.create(
            organization=unrelated_org,
            user=outsider,
            role=Membership.Role.MEMBER,
        )
        self.client.force_authenticate(outsider)

        decisions_before = PolicyDecision.objects.count()
        audit_before = AuditEvent.objects.count()
        response = self.client.post(
            f"/api/v1/datasets/{self.dataset_b.pk}/policy-checks/",
            {"action": "model.train", "purpose": "model_training"},
            format="json",
        )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(PolicyDecision.objects.count(), decisions_before)
        self.assertEqual(AuditEvent.objects.count(), audit_before)

    def test_direct_grantee_can_check_its_grant_without_tenant_membership(self):
        self.client.force_authenticate(self.subject)
        decisions_before = PolicyDecision.objects.count()
        response = self.client.post(
            f"/api/v1/datasets/{self.dataset_b.pk}/policy-checks/",
            {"action": "model.train", "purpose": "model_training"},
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data["allowed"])
        self.assertEqual(PolicyDecision.objects.count(), decisions_before + 1)
        decision = PolicyDecision.objects.latest("created_at")
        self.assertEqual(decision.subject_id, self.subject.pk)
        self.assertEqual(decision.dataset_id, self.dataset_b.pk)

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
