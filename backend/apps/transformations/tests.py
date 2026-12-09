import hashlib
import json
import threading
import time
import unittest
from datetime import timedelta
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import DatabaseError, connection, transaction
from django.test import TestCase, TransactionTestCase
from rest_framework.test import APIClient

from apps.audit.models import AuditEvent
from apps.datasets.models import Dataset, DatasetVersion
from apps.evidence.models import EvidenceItem
from apps.inspection.models import InspectionRun
from apps.inspection.services import execute_inspection
from apps.intake.management.commands.scan_quarantine import process_artifact
from apps.intake.models import Artifact
from apps.intake.storage import quarantine_storage
from apps.intake.tasks import dispatch_quarantine_scan_outbox_task
from apps.lineage.models import LineageEvent, LineageEventDataset
from apps.organizations.models import Membership, Organization
from apps.passport.models import PassportSnapshot
from apps.policy.models import AccessGrant, GrantEvent, PolicyDecision
from apps.policy.services import change_grant_lifecycle, create_grant, evaluate_access
from django.utils import timezone

from .models import (
    TransformationApproval,
    TransformationExecution,
    TransformationOutboxEvent,
    TransformationProposal,
    TransformationStorageObject,
    TransformationVerification,
)
from .services import (
    TransformationError,
    complete_verification,
    execute_transformation,
    reconcile_transformation_storage_objects,
)
from .tasks import (
    OUTBOX_MAX_ATTEMPTS,
    dispatch_transformation_outbox_task,
    redrive_transformation_outbox_event,
)

User = get_user_model()


class TransformationTrustLoopTests(TestCase):
    def setUp(self):
        cache.clear()
        seed_transformation_fixture(self)

    def tearDown(self):
        clean_transformation_fixture(self)

    def create_proposal_api(self, *, client=None, operation="drop_exact_duplicate_rows", finding_ids=None,
                            evidence_ids=None, source_inspection=None):
        client = client or self.member_client
        return client.post(
            f"/api/v1/datasets/{self.dataset.pk}/versions/{self.source_version.pk}/transformations/",
            {
                "source_inspection": str((source_inspection or self.source_inspection).pk),
                "operation": operation,
                "parameters": {},
                "purpose": AccessGrant.Purpose.QUALITY,
                "finding_ids": finding_ids if finding_ids is not None else [str(self.duplicate_finding.pk)],
                "evidence_ids": evidence_ids if evidence_ids is not None else [str(self.evidence.pk)],
            },
            format="json",
        )

    def create_approved_proposal(self):
        response = self.create_proposal_api()
        self.assertEqual(response.status_code, 201, response.data)
        proposal_id = response.data["id"]
        decision = self.owner_client.post(
            f"/api/v1/transformations/{proposal_id}/decision/",
            {"decision": "approved", "rationale": "Exact duplicate rows reviewed."},
            format="json",
        )
        self.assertEqual(decision.status_code, 201, decision.data)
        return TransformationProposal.objects.get(pk=proposal_id)

    def add_transform_grant(self):
        grant = create_grant(
            organization=self.organization, actor=self.admin,
            dataset=self.dataset, dataset_version=self.source_version,
            subject_user=self.member, action=AccessGrant.Action.TRANSFORM,
            purpose=AccessGrant.Purpose.QUALITY, basis="Test authorization", evidence_item=self.evidence,
        )
        change_grant_lifecycle(
            grant=grant, event_type=GrantEvent.EventType.APPROVED,
            actor=self.owner, reason="Independent test approval",
        )
        return grant

    @staticmethod
    def clean_scanner():
        scanner = MagicMock()
        scanner.scan_stream.side_effect = lambda stream, max_bytes: {
            "result": "clean", "response": "stream: OK", "bytes_scanned": len(stream.read()),
        }
        scanner.version.return_value = "test scanner 1"
        return scanner

    def create_succeeded_execution(self):
        proposal = self.create_approved_proposal()
        self.add_transform_grant()
        execution = queue_execution_for_test(proposal, self.member)
        self.assertEqual(execute_transformation(execution_id=execution.pk), TransformationExecution.State.SUCCEEDED)
        execution.refresh_from_db()
        return execution

    def create_dead_letter_event(self):
        proposal = self.create_approved_proposal()
        self.add_transform_grant()
        execution = queue_execution_for_test(proposal, self.member)
        event = TransformationOutboxEvent.objects.get(execution=execution)
        with patch(
            "apps.transformations.tasks.execute_transformation_task.apply_async",
            side_effect=RuntimeError("broker unavailable"),
        ):
            for _ in range(OUTBOX_MAX_ATTEMPTS):
                event.next_attempt_at = timezone.now() - timedelta(seconds=1)
                event.save(update_fields=["next_attempt_at"])
                dispatch_transformation_outbox_task.run()
                event.refresh_from_db()
        event.refresh_from_db()
        self.assertEqual(event.status, TransformationOutboxEvent.Status.DEAD)
        self.assertEqual(execution.state, TransformationExecution.State.QUEUED)
        return execution, event

    def scan_and_inspect(self, artifact, *, requested_by=None):
        if artifact.state == Artifact.State.QUARANTINED:
            process_artifact(artifact.pk, scanner=self.clean_scanner())
            artifact.refresh_from_db()
        run = InspectionRun.objects.create(
            organization=self.organization,
            dataset_version=artifact.dataset_version,
            artifact=artifact,
            requested_by=requested_by or self.member,
            artifact_storage_key=artifact.file.name,
            artifact_checksum_sha256=artifact.checksum_sha256,
            artifact_byte_size=artifact.byte_size,
        )
        execute_inspection(run)
        run.refresh_from_db()
        return run

    def create_artifact(self, version, content, filename):
        artifact = Artifact(
            dataset_version=version,
            original_filename=filename,
            detected_format="csv",
            checksum_sha256=hashlib.sha256(content).hexdigest(),
            byte_size=len(content),
        )
        artifact.file.save(filename, SimpleUploadedFile(filename, content), save=False)
        artifact.save()
        return artifact

    def test_successful_end_to_end_transformation_preserves_source_and_updates_passport(self):
        proposal = self.create_approved_proposal()
        self.add_transform_grant()
        queued = self.member_client.post(
            f"/api/v1/transformations/{proposal.pk}/executions/", {}, format="json",
        )
        self.assertEqual(queued.status_code, 202, queued.data)
        execution = TransformationExecution.objects.get(pk=queued.data["id"])
        self.assertEqual(execution.state, TransformationExecution.State.QUEUED)
        self.assertTrue(TransformationOutboxEvent.objects.filter(execution=execution).exists())

        result = execute_transformation(execution_id=execution.pk)
        execution.refresh_from_db()
        self.assertEqual(result, TransformationExecution.State.SUCCEEDED)
        self.assertEqual(execution.state, TransformationExecution.State.SUCCEEDED)

        output_artifact = execution.output_artifact
        self.assertEqual(output_artifact.state, Artifact.State.QUARANTINED)
        scanner = self.clean_scanner()
        process_artifact(output_artifact.pk, scanner=scanner)
        output_artifact.refresh_from_db()
        output_inspection = InspectionRun.objects.create(
            organization=self.organization,
            dataset_version=execution.output_version,
            artifact=output_artifact,
            requested_by=self.member,
            artifact_storage_key=output_artifact.file.name,
            artifact_checksum_sha256=output_artifact.checksum_sha256,
            artifact_byte_size=output_artifact.byte_size,
        )
        execute_inspection(output_inspection)

        verify_response = self.owner_client.post(
            f"/api/v1/transformation-executions/{execution.pk}/verify/", {}, format="json",
        )
        self.assertEqual(verify_response.status_code, 200, verify_response.data)
        verification = TransformationVerification.objects.get(execution=execution)
        self.assertEqual(verification.state, TransformationVerification.State.COMPLETED)

        self.source_version.refresh_from_db()
        self.source_artifact.refresh_from_db()
        with self.source_artifact.file.open("rb") as source:
            self.assertEqual(source.read(), self.source_bytes)
        self.assertEqual(self.source_version.checksum_sha256, hashlib.sha256(self.source_bytes).hexdigest())
        self.assertEqual(self.dataset.versions.count(), 2)
        output_version = execution.output_version
        self.assertEqual(output_version.version_number, 2)
        self.assertEqual(output_version.record_count, 2)
        self.assertEqual(output_version.provenance_declaration["source_version_id"], str(self.source_version.pk))
        self.assertEqual(output_version.provenance_declaration["transformation_execution_id"], str(execution.pk))
        self.assertEqual(execution.output_artifact.state, Artifact.State.CLEAN)
        self.assertEqual(verification.output_inspection.state, InspectionRun.State.COMPLETED)
        self.assertEqual(verification.output_inspection.summary["duplicate_row_count"], 0)
        self.assertEqual(verification.comparison["record_count_before"], 3)
        self.assertEqual(verification.comparison["record_count_after"], 2)
        self.assertEqual(verification.comparison["rows_removed"], 1)
        self.assertIn("quality.duplicate_rows", verification.comparison["finding_codes_before"])
        self.assertNotIn("quality.duplicate_rows", verification.comparison["finding_codes_after"])
        self.assertEqual(verification.before_readiness.dataset_version_id, self.source_version.pk)
        self.assertEqual(verification.after_readiness.dataset_version_id, output_version.pk)
        self.assertEqual(execution.execution_policy_decision.action, AccessGrant.Action.TRANSFORM)
        self.assertTrue(execution.execution_policy_decision.allowed)

        passport = verification.passport
        self.assertIsInstance(passport, PassportSnapshot)
        self.assertEqual(passport.dataset_version_id, output_version.pk)
        history = passport.content["transformations"]
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["execution_id"], str(execution.pk))
        self.assertEqual(history[0]["finding_ids"], [str(self.duplicate_finding.pk)])
        self.assertEqual(history[0]["evidence_ids"], [str(self.evidence.pk)])
        self.assertEqual(passport.checksum_sha256, hashlib.sha256(
            json.dumps(passport.content, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str).encode()
        ).hexdigest())
        self.assertTrue(PolicyDecision.objects.filter(pk=execution.policy_decision_id, allowed=True).exists())
        self.assertTrue(AuditEvent.objects.filter(event_type="transformation.proposed").exists())
        self.assertTrue(AuditEvent.objects.filter(event_type="transformation.queued").exists())
        self.assertTrue(AuditEvent.objects.filter(event_type="transformation.verified").exists())
        lineage = LineageEvent.objects.get(organization=self.organization, run_id=execution.pk)
        lineage_links = {
            item.direction: item.node.mapped_version_id
            for item in LineageEventDataset.objects.filter(event=lineage).select_related("node")
        }
        self.assertEqual(lineage_links, {
            LineageEventDataset.Direction.INPUT: self.source_version.pk,
            LineageEventDataset.Direction.OUTPUT: output_version.pk,
        })
        self.assertEqual(lineage.facets_summary["source_version_id"], str(self.source_version.pk))
        self.assertEqual(lineage.facets_summary["output_version_id"], str(output_version.pk))
        audit_event = AuditEvent.objects.get(
            organization=self.organization, event_type="transformation.verified"
        )
        with self.assertRaises(ValidationError):
            audit_event.save()

    def test_verification_and_passport_are_bound_to_execution_output_artifact(self):
        execution = self.create_succeeded_execution()
        output_artifact = execution.output_artifact
        self.scan_and_inspect(output_artifact)

        substitute = self.create_artifact(
            execution.output_version,
            b"id,value\n1,alpha\n2,beta\n",
            "later-copy.csv",
        )
        self.scan_and_inspect(substitute)

        verification = complete_verification(execution=execution, actor=self.owner)
        self.assertEqual(verification.output_inspection.artifact_id, output_artifact.pk)
        self.assertEqual(verification.after_readiness.snapshot["source_references"]["artifact"]["id"], str(output_artifact.pk))
        self.assertEqual(
            verification.after_readiness.snapshot["source_references"]["inspection_run"]["id"],
            str(verification.output_inspection_id),
        )
        self.assertEqual(verification.passport.content["security"]["artifact_id"], str(output_artifact.pk))
        self.assertNotEqual(substitute.pk, output_artifact.pk)

    def test_verification_rejects_stale_inspection_provenance(self):
        execution = self.create_succeeded_execution()
        self.scan_and_inspect(execution.output_artifact)
        InspectionRun.objects.filter(artifact=execution.output_artifact).update(verified_sha256="f" * 64)

        with self.assertRaises(TransformationError):
            complete_verification(execution=execution, actor=self.owner)

    def test_verification_rejects_output_checksum_mismatch(self):
        execution = self.create_succeeded_execution()
        self.scan_and_inspect(execution.output_artifact)
        with execution.output_artifact.file.open("wb") as changed:
            changed.write(b"id,value\n9,tampered\n")

        with self.assertRaises(TransformationError):
            complete_verification(execution=execution, actor=self.owner)

    def test_verification_rejects_output_artifact_from_another_version(self):
        execution = self.create_succeeded_execution()
        self.scan_and_inspect(execution.output_artifact)
        wrong_version = DatasetVersion.objects.create(
            dataset=self.dataset,
            version_number=3,
            label="unrelated",
            checksum_sha256=hashlib.sha256(b"unrelated").hexdigest(),
            byte_size=len(b"unrelated"),
            created_by=self.member,
        )
        wrong_artifact = self.create_artifact(wrong_version, b"unrelated", "unrelated.csv")
        TransformationExecution.objects.filter(pk=execution.pk).update(output_artifact=wrong_artifact)

        with self.assertRaises(TransformationError):
            complete_verification(execution=execution, actor=self.owner)

    def test_successful_republication_does_not_exhaust_broker_failure_budget(self):
        proposal = self.create_approved_proposal()
        self.add_transform_grant()
        execution = queue_execution_for_test(proposal, self.member)
        event = TransformationOutboxEvent.objects.get(execution=execution)

        with patch("apps.transformations.tasks.execute_transformation_task.apply_async") as publish:
            for _ in range(OUTBOX_MAX_ATTEMPTS + 1):
                event.next_attempt_at = timezone.now() - timedelta(seconds=1)
                event.save(update_fields=["next_attempt_at"])
                dispatch_transformation_outbox_task.run()

        execution.refresh_from_db()
        event.refresh_from_db()
        self.assertEqual(execution.state, TransformationExecution.State.QUEUED)
        self.assertEqual(event.status, TransformationOutboxEvent.Status.PUBLISHED)
        self.assertEqual(event.attempts, 0)
        self.assertEqual(event.publication_count, OUTBOX_MAX_ATTEMPTS + 1)
        self.assertEqual(publish.call_count, OUTBOX_MAX_ATTEMPTS + 1)

    def test_partial_batch_publication_keeps_failed_execution_queued(self):
        executions = []
        for _ in range(2):
            proposal = self.create_approved_proposal()
            if not executions:
                self.add_transform_grant()
            executions.append(queue_execution_for_test(proposal, self.member))

        with patch(
            "apps.transformations.tasks.execute_transformation_task.apply_async",
            side_effect=[None, RuntimeError("broker unavailable")],
        ):
            result = dispatch_transformation_outbox_task.run()

        self.assertEqual(result["published"], 1)
        self.assertEqual(result["retried"], 1)
        self.assertEqual(TransformationOutboxEvent.objects.get(execution=executions[0]).status, "published")
        failed_event = TransformationOutboxEvent.objects.get(execution=executions[1])
        self.assertEqual(failed_event.status, "pending")
        self.assertEqual(failed_event.attempts, 1)
        for execution in executions:
            execution.refresh_from_db()
            self.assertEqual(execution.state, TransformationExecution.State.QUEUED)

    def test_storage_write_survives_failure_for_later_reconciliation(self):
        proposal = self.create_approved_proposal()
        self.add_transform_grant()
        execution = queue_execution_for_test(proposal, self.member)
        storage = self.source_artifact.file.storage

        with patch("apps.transformations.services._lineage_for_execution", side_effect=RuntimeError("db failure")):
            with patch.object(storage, "delete", wraps=storage.delete) as delete:
                self.assertEqual(execute_transformation(execution_id=execution.pk), TransformationExecution.State.FAILED)
                delete.assert_not_called()

        candidate = TransformationStorageObject.objects.get(execution=execution)
        self.assertEqual(candidate.state, TransformationStorageObject.State.STORED)
        self.assertTrue(quarantine_storage.exists(candidate.storage_key))
        TransformationStorageObject.objects.filter(pk=candidate.pk).update(
            created_at=timezone.now() - timedelta(days=1)
        )
        result = reconcile_transformation_storage_objects(older_than=timedelta(hours=1))
        candidate.refresh_from_db()
        self.assertEqual(result["reconciled"], 1)
        self.assertEqual(candidate.state, TransformationStorageObject.State.RECONCILED)
        self.assertFalse(quarantine_storage.exists(candidate.storage_key))

    def test_dead_letter_can_be_redriven_without_failing_execution(self):
        proposal = self.create_approved_proposal()
        self.add_transform_grant()
        execution = queue_execution_for_test(proposal, self.member)
        event = TransformationOutboxEvent.objects.get(execution=execution)

        with patch(
            "apps.transformations.tasks.execute_transformation_task.apply_async",
            side_effect=RuntimeError("broker unavailable"),
        ):
            for _ in range(OUTBOX_MAX_ATTEMPTS):
                event.next_attempt_at = timezone.now() - timedelta(seconds=1)
                event.save(update_fields=["next_attempt_at"])
                dispatch_transformation_outbox_task.run()
                event.refresh_from_db()

        execution.refresh_from_db()
        event.refresh_from_db()
        self.assertEqual(event.status, TransformationOutboxEvent.Status.DEAD)
        self.assertEqual(execution.state, TransformationExecution.State.QUEUED)
        self.assertTrue(redrive_transformation_outbox_event(
            event_id=event.pk, actor=self.owner, reason="Transient broker outage resolved",
        ))
        event.refresh_from_db()
        self.assertEqual(event.status, TransformationOutboxEvent.Status.PENDING)
        self.assertEqual(event.attempts, 0)

        with patch("apps.transformations.tasks.execute_transformation_task.apply_async"):
            result = dispatch_transformation_outbox_task.run()
        self.assertEqual(result["published"], 1)
        event.refresh_from_db()
        self.assertEqual(event.status, TransformationOutboxEvent.Status.PUBLISHED)
        self.assertEqual(event.publication_count, 1)

    def test_duplicate_worker_delivery_creates_only_one_output_version(self):
        proposal = self.create_approved_proposal()
        self.add_transform_grant()
        execution = queue_execution_for_test(proposal, self.member)

        self.assertEqual(execute_transformation(execution_id=execution.pk), TransformationExecution.State.SUCCEEDED)
        version_count = DatasetVersion.objects.filter(dataset=self.dataset).count()
        self.assertEqual(execute_transformation(execution_id=execution.pk), TransformationExecution.State.SUCCEEDED)

        self.assertEqual(DatasetVersion.objects.filter(dataset=self.dataset).count(), version_count)
        self.assertEqual(TransformationOutboxEvent.objects.get(execution=execution).status, "consumed")

    def test_preview_rejects_unsupported_format_before_creating_proposal(self):
        # Simulate a legacy/corrupt row; normal Artifact.save() correctly seals
        # verified content metadata against mutation.
        Artifact.objects.filter(pk=self.source_artifact.pk).update(detected_format="json")
        self.source_artifact.refresh_from_db()
        unsupported = self.create_proposal_api()
        self.assertEqual(unsupported.status_code, 400)
        self.assertEqual(TransformationProposal.objects.count(), 0)

    def test_invalid_operation_and_missing_evidence_are_rejected(self):
        invalid = self.create_proposal_api(operation="execute_python")
        self.assertEqual(invalid.status_code, 400)
        missing_evidence = self.create_proposal_api(evidence_ids=[])
        self.assertEqual(missing_evidence.status_code, 400)
        self.assertEqual(TransformationProposal.objects.count(), 0)

    def test_proposal_finding_and_evidence_links_are_immutable_after_creation(self):
        response = self.create_proposal_api()
        self.assertEqual(response.status_code, 201, response.data)
        proposal = TransformationProposal.objects.get(pk=response.data["id"])
        self.assertTrue(proposal.links_sealed)
        # m2m clear() uses atomic(savepoint=False); isolate the expected signal
        # exception in a savepoint so TestCase teardown can still query normally.
        with transaction.atomic():
            with self.assertRaises(ValidationError):
                proposal.findings.clear()
        with transaction.atomic():
            with self.assertRaises(ValidationError):
                proposal.evidence.clear()

    def test_proposal_rejects_findings_from_another_inspection(self):
        other_run = InspectionRun.objects.create(
            organization=self.organization, dataset_version=self.source_version,
            artifact=self.source_artifact, requested_by=self.member,
            artifact_storage_key=self.source_artifact.file.name,
            artifact_checksum_sha256=self.source_artifact.checksum_sha256,
            artifact_byte_size=self.source_artifact.byte_size,
        )
        execute_inspection(other_run)
        other_finding = other_run.findings.get(code="quality.duplicate_rows")
        response = self.create_proposal_api(
            finding_ids=[str(other_finding.pk)], source_inspection=self.source_inspection,
        )
        self.assertEqual(response.status_code, 400)

    def test_proposer_and_non_admin_cannot_approve(self):
        response = self.create_proposal_api()
        proposal_id = response.data["id"]
        self.assertEqual(response.status_code, 201)
        self.member_client.force_authenticate(self.member)
        self.assertEqual(self.member_client.post(
            f"/api/v1/transformations/{proposal_id}/decision/",
            {"decision": "approved", "rationale": "Self approval"}, format="json",
        ).status_code, 403)
        self.admin_client = APIClient()
        self.admin_client.force_authenticate(self.admin)
        self.assertEqual(self.admin_client.post(
            f"/api/v1/transformations/{proposal_id}/decision/",
            {"decision": "approved", "rationale": "Admin review"}, format="json",
        ).status_code, 201)

    def test_execution_requires_approval_and_current_policy_grant(self):
        response = self.create_proposal_api()
        proposal_id = response.data["id"]
        denied = self.member_client.post(f"/api/v1/transformations/{proposal_id}/executions/", {}, format="json")
        self.assertEqual(denied.status_code, 403)
        self.owner_client.post(
            f"/api/v1/transformations/{proposal_id}/decision/",
            {"decision": "approved", "rationale": "Reviewed"}, format="json",
        )
        denied = self.member_client.post(f"/api/v1/transformations/{proposal_id}/executions/", {}, format="json")
        self.assertEqual(denied.status_code, 403)
        denied_decision = PolicyDecision.objects.filter(
            action=AccessGrant.Action.TRANSFORM, allowed=False
        ).latest("created_at")
        self.assertTrue(AuditEvent.objects.filter(
            target_type="policy_decision", target_id=str(denied_decision.pk), event_type="policy.decision"
        ).exists())
        self.assertFalse(TransformationExecution.objects.exists())

    @unittest.skipUnless(
        connection.vendor == "postgresql",
        "PostgreSQL transformation approval binding regression",
    )
    def test_approved_proposal_source_version_cannot_be_repointed_with_sql(self):
        proposal = self.create_approved_proposal()
        approval = proposal.approval
        alternate_version = DatasetVersion.objects.create(
            dataset=self.dataset,
            version_number=2,
            label="unapproved alternate source",
            created_by=self.member,
        )

        with self.assertRaises(DatabaseError):
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(
                        "UPDATE transformations_transformationproposal "
                        "SET source_version_id = %s WHERE id = %s",
                        [alternate_version.pk, proposal.pk],
                    )

        with self.assertRaises(DatabaseError):
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(
                        "UPDATE transformations_transformationapproval "
                        "SET decision = %s WHERE id = %s",
                        [TransformationApproval.Decision.REJECTED, approval.pk],
                    )

        proposal.refresh_from_db()
        approval.refresh_from_db()
        self.assertEqual(proposal.source_version_id, self.source_version.pk)
        self.assertEqual(approval.decision, TransformationApproval.Decision.APPROVED)

    @unittest.skipUnless(
        connection.vendor == "postgresql",
        "PostgreSQL transformation decision binding regression",
    )
    def test_execution_decision_cannot_be_rebound_to_another_version_with_sql(self):
        execution = self.create_succeeded_execution()
        alternate_version = DatasetVersion.objects.create(
            dataset=self.dataset,
            version_number=999,
            label="unapproved execution version",
            created_by=self.member,
        )
        wrong_decision = evaluate_access(
            actor=self.member,
            dataset=self.dataset,
            action="dataset.transform",
            purpose=execution.proposal.purpose,
            dataset_version=alternate_version,
        )

        with self.assertRaises(DatabaseError):
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(
                        "UPDATE transformations_transformationexecution "
                        "SET execution_policy_decision_id = %s WHERE id = %s",
                        [wrong_decision.pk, execution.pk],
                    )

        execution.refresh_from_db()
        self.assertNotEqual(
            execution.execution_policy_decision_id, wrong_decision.pk
        )

    def test_duplicate_execution_requests_create_only_one_execution(self):
        proposal = self.create_approved_proposal()
        self.add_transform_grant()
        url = f"/api/v1/transformations/{proposal.pk}/executions/"
        first = self.member_client.post(url, {}, format="json")
        second = self.member_client.post(url, {}, format="json")
        self.assertEqual(first.status_code, 202, first.data)
        self.assertEqual(second.status_code, 409, second.data)
        self.assertEqual(TransformationExecution.objects.filter(proposal=proposal).count(), 1)
        self.assertEqual(TransformationOutboxEvent.objects.filter(execution__proposal=proposal).count(), 1)

    def test_queue_audit_failure_rolls_back_policy_and_execution_records(self):
        proposal = self.create_approved_proposal()
        self.add_transform_grant()
        before_decisions = PolicyDecision.objects.count()
        with patch("apps.transformations.services.record_event", side_effect=RuntimeError("audit unavailable")):
            with self.assertRaisesRegex(RuntimeError, "audit unavailable"):
                from .services import queue_execution
                queue_execution(proposal=proposal, actor=self.member)
        self.assertEqual(PolicyDecision.objects.count(), before_decisions)
        self.assertFalse(TransformationExecution.objects.filter(proposal=proposal).exists())
        self.assertFalse(TransformationOutboxEvent.objects.filter(execution__proposal=proposal).exists())

    def test_source_mutation_after_approval_fails_without_output(self):
        proposal = self.create_approved_proposal()
        self.add_transform_grant()
        execution = queue_execution_for_test(proposal, self.member)
        with self.source_artifact.file.open("wb") as changed:
            changed.write(b"id,value\n1,changed\n")
        result = execute_transformation(execution_id=execution.pk)
        execution.refresh_from_db()
        self.assertEqual(result, TransformationExecution.State.FAILED)
        self.assertEqual(execution.error_code, "source_integrity_failed")
        self.assertIsNone(execution.output_version_id)
        self.assertEqual(self.dataset.versions.count(), 1)

    def test_inactive_membership_after_queue_prevents_execution(self):
        proposal = self.create_approved_proposal()
        self.add_transform_grant()
        execution = queue_execution_for_test(proposal, self.member)
        Membership.objects.filter(organization=self.organization, user=self.member).update(is_active=False)
        result = execute_transformation(execution_id=execution.pk)
        execution.refresh_from_db()
        self.assertEqual(result, TransformationExecution.State.FAILED)
        self.assertEqual(execution.error_code, "actor_membership_revoked")
        self.assertIsNone(execution.output_version_id)
        self.assertEqual(self.dataset.versions.count(), 1)

    def test_membership_revoked_after_queue_blocks_before_source_read_or_output_staging(self):
        proposal = self.create_approved_proposal()
        self.add_transform_grant()
        execution = queue_execution_for_test(proposal, self.member)
        Membership.objects.filter(
            organization=self.organization, user=self.member
        ).update(is_active=False)

        with patch("apps.transformations.services.preview_tabular_transformation") as preview, \
                patch("apps.transformations.services._stage_output_object") as stage, \
                patch("apps.transformations.services.quarantine_storage.save") as storage_save:
            result = execute_transformation(execution_id=execution.pk)

        execution.refresh_from_db()
        self.assertEqual(result, TransformationExecution.State.FAILED)
        self.assertEqual(execution.error_code, "actor_membership_revoked")
        self.assertIsNone(execution.output_artifact_id)
        self.assertFalse(TransformationStorageObject.objects.filter(execution=execution).exists())
        self.assertEqual(self.dataset.versions.count(), 1)
        preview.assert_not_called()
        stage.assert_not_called()
        storage_save.assert_not_called()

    def test_role_downgraded_after_queue_blocks_before_source_read_or_output_staging(self):
        proposal = self.create_approved_proposal()
        self.add_transform_grant()
        execution = queue_execution_for_test(proposal, self.member)
        Membership.objects.filter(
            organization=self.organization, user=self.member
        ).update(role=Membership.Role.AUDITOR)

        with patch("apps.transformations.services.preview_tabular_transformation") as preview, \
                patch("apps.transformations.services._stage_output_object") as stage:
            result = execute_transformation(execution_id=execution.pk)

        execution.refresh_from_db()
        self.assertEqual(result, TransformationExecution.State.FAILED)
        self.assertEqual(execution.error_code, "actor_membership_revoked")
        self.assertFalse(TransformationStorageObject.objects.filter(execution=execution).exists())
        self.assertEqual(self.dataset.versions.count(), 1)
        preview.assert_not_called()
        stage.assert_not_called()

    def test_policy_revoked_after_queue_blocks_before_source_read_or_output_staging(self):
        proposal = self.create_approved_proposal()
        grant = self.add_transform_grant()
        execution = queue_execution_for_test(proposal, self.member)
        change_grant_lifecycle(
            grant=grant, event_type=GrantEvent.EventType.REVOKED,
            actor=self.owner, reason="Authorization withdrawn before execution",
        )

        with patch("apps.transformations.services.preview_tabular_transformation") as preview, \
                patch("apps.transformations.services._stage_output_object") as stage:
            result = execute_transformation(execution_id=execution.pk)

        execution.refresh_from_db()
        denied = PolicyDecision.objects.filter(
            action=AccessGrant.Action.TRANSFORM, allowed=False,
        ).latest("created_at")
        self.assertEqual(result, TransformationExecution.State.FAILED)
        self.assertEqual(execution.error_code, "policy_denied")
        self.assertEqual(execution.execution_policy_decision_id, denied.pk)
        self.assertIsNone(execution.output_artifact_id)
        self.assertFalse(TransformationStorageObject.objects.filter(execution=execution).exists())
        self.assertEqual(self.dataset.versions.count(), 1)
        preview.assert_not_called()
        stage.assert_not_called()

    def test_authorization_revoked_during_processing_is_caught_by_final_check(self):
        proposal = self.create_approved_proposal()
        grant = self.add_transform_grant()
        execution = queue_execution_for_test(proposal, self.member)
        from . import services as transformation_services

        real_stage_output_object = transformation_services._stage_output_object

        def stage_then_revoke(*, execution, output_bytes, checksum_sha256):
            candidate = real_stage_output_object(
                execution=execution,
                output_bytes=output_bytes,
                checksum_sha256=checksum_sha256,
            )
            change_grant_lifecycle(
                grant=grant,
                event_type=GrantEvent.EventType.REVOKED,
                actor=self.owner,
                reason="Revoked while the worker was processing",
            )
            return candidate

        with patch(
            "apps.transformations.services._stage_output_object",
            side_effect=stage_then_revoke,
        ):
            result = execute_transformation(execution_id=execution.pk)

        execution.refresh_from_db()
        self.assertEqual(result, TransformationExecution.State.FAILED)
        self.assertEqual(execution.error_code, "policy_denied")
        self.assertIsNone(execution.output_version_id)
        self.assertIsNone(execution.output_artifact_id)
        self.assertEqual(self.dataset.versions.count(), 1)
        candidate = TransformationStorageObject.objects.get(execution=execution)
        self.assertEqual(candidate.state, TransformationStorageObject.State.STORED)
        self.assertEqual(candidate.last_error, "execution_failed_before_registration")
        self.assertTrue(quarantine_storage.exists(candidate.storage_key))

        TransformationStorageObject.objects.filter(pk=candidate.pk).update(
            created_at=timezone.now() - timedelta(days=1)
        )
        reconciled = reconcile_transformation_storage_objects(older_than=timedelta(hours=1))
        candidate.refresh_from_db()
        self.assertEqual(reconciled["reconciled"], 1)
        self.assertEqual(candidate.state, TransformationStorageObject.State.RECONCILED)
        self.assertFalse(quarantine_storage.exists(candidate.storage_key))

    def test_owner_redrives_dead_letter_through_supported_api_with_audit(self):
        execution, event = self.create_dead_letter_event()
        response = self.owner_client.post(
            f"/api/v1/transformation-outbox-events/{event.pk}/redrive/",
            {"reason": "Broker outage resolved by operations"},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(response.data["redriven"])
        self.assertEqual(response.data["event_status"], TransformationOutboxEvent.Status.PENDING)
        self.assertEqual(response.data["execution_state"], TransformationExecution.State.QUEUED)
        event.refresh_from_db()
        self.assertEqual(event.status, TransformationOutboxEvent.Status.PENDING)
        self.assertEqual(event.attempts, 0)
        audit = AuditEvent.objects.get(
            organization=self.organization,
            event_type="transformation.outbox.redriven",
            target_id=str(event.pk),
        )
        self.assertEqual(audit.actor_id, self.owner.pk)
        self.assertEqual(audit.metadata["reason"], "Broker outage resolved by operations")
        self.assertEqual(audit.metadata["broker_attempts"], OUTBOX_MAX_ATTEMPTS)
        self.assertEqual(audit.metadata["outbox_event_id"], str(event.pk))

    def test_non_admin_and_wrong_organization_cannot_redrive(self):
        _, event = self.create_dead_letter_event()
        member_response = self.member_client.post(
            f"/api/v1/transformation-outbox-events/{event.pk}/redrive/",
            {"reason": "Not my role"}, format="json",
        )
        self.assertEqual(member_response.status_code, 403)
        other_client = APIClient()
        other_client.force_authenticate(self.other_user)
        other_response = other_client.post(
            f"/api/v1/transformation-outbox-events/{event.pk}/redrive/",
            {"reason": "Wrong organization"}, format="json",
        )
        self.assertEqual(other_response.status_code, 404)
        event.refresh_from_db()
        self.assertEqual(event.status, TransformationOutboxEvent.Status.DEAD)

    def test_duplicate_redrive_is_rejected_without_duplicate_publication_or_audit(self):
        _, event = self.create_dead_letter_event()
        url = f"/api/v1/transformation-outbox-events/{event.pk}/redrive/"
        first = self.owner_client.post(url, {"reason": "First operational redrive"}, format="json")
        second = self.owner_client.post(url, {"reason": "Duplicate operational redrive"}, format="json")
        self.assertEqual(first.status_code, 200, first.data)
        self.assertEqual(second.status_code, 409, second.data)
        self.assertFalse(second.data["redriven"])
        event.refresh_from_db()
        self.assertEqual(event.status, TransformationOutboxEvent.Status.PENDING)
        self.assertEqual(event.attempts, 0)
        self.assertEqual(
            AuditEvent.objects.filter(
                event_type="transformation.outbox.redriven", target_id=str(event.pk)
            ).count(),
            1,
        )

    def test_redrive_does_not_bypass_policy_or_worker_authorization(self):
        execution, event = self.create_dead_letter_event()
        grant = AccessGrant.objects.get(subject_user=self.member, action=AccessGrant.Action.TRANSFORM)
        change_grant_lifecycle(
            grant=grant, event_type=GrantEvent.EventType.REVOKED,
            actor=self.owner, reason="Revoked before redrive",
        )
        response = self.owner_client.post(
            f"/api/v1/transformation-outbox-events/{event.pk}/redrive/",
            {"reason": "Retry broker delivery only"}, format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)

        result = execute_transformation(execution_id=execution.pk)
        execution.refresh_from_db()
        self.assertEqual(result, TransformationExecution.State.FAILED)
        self.assertEqual(execution.error_code, "policy_denied")
        self.assertIsNone(execution.output_artifact_id)
        self.assertEqual(self.dataset.versions.count(), 1)

    def test_redrive_audit_failure_rolls_back_event_reset(self):
        _, event = self.create_dead_letter_event()
        original_next_attempt = event.next_attempt_at
        with patch("apps.transformations.tasks.record_event", side_effect=RuntimeError("audit unavailable")):
            with self.assertRaisesRegex(RuntimeError, "audit unavailable"):
                redrive_transformation_outbox_event(
                    event_id=event.pk,
                    actor=self.owner,
                    reason="Broker outage resolved",
                )
        event.refresh_from_db()
        self.assertEqual(event.status, TransformationOutboxEvent.Status.DEAD)
        self.assertEqual(event.attempts, OUTBOX_MAX_ATTEMPTS)
        self.assertEqual(event.next_attempt_at, original_next_attempt)

    def test_invalid_execution_input_fails_without_creating_output_version(self):
        proposal = self.create_approved_proposal()
        self.add_transform_grant()
        execution = queue_execution_for_test(proposal, self.member)
        from unittest.mock import patch
        with patch("apps.transformations.services.preview_tabular_transformation", side_effect=TransformationError("source_integrity_failed")):
            result = execute_transformation(execution_id=execution.pk)
        execution.refresh_from_db()
        verification = TransformationVerification.objects.get(execution=execution)
        self.assertEqual(result, TransformationExecution.State.FAILED)
        self.assertEqual(execution.state, TransformationExecution.State.FAILED)
        self.assertEqual(execution.error_code, "source_integrity_failed")
        self.assertIsNone(execution.output_version_id)
        self.assertEqual(verification.state, TransformationVerification.State.FAILED)
        self.assertEqual(self.dataset.versions.count(), 1)

    def test_rejected_output_scan_blocks_verification(self):
        proposal = self.create_approved_proposal()
        self.add_transform_grant()
        execution = queue_execution_for_test(proposal, self.member)
        self.assertEqual(execute_transformation(execution_id=execution.pk), TransformationExecution.State.SUCCEEDED)
        execution.refresh_from_db()
        scanner = self.clean_scanner()
        scanner.scan_stream.side_effect = None
        scanner.scan_stream.return_value = {"result": "infected", "response": "blocked", "bytes_scanned": 5}
        with patch("apps.intake.tasks.scan_quarantine_artifact_task.apply_async") as dispatch:
            dispatch_quarantine_scan_outbox_task.run()
        scan_args = dispatch.call_args.kwargs["args"]
        process_artifact(
            scan_args[0], event_id=scan_args[1], lease_token=scan_args[2], scanner=scanner
        )
        response = self.owner_client.post(
            f"/api/v1/transformation-executions/{execution.pk}/verify/", {}, format="json",
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(Artifact.objects.get(pk=execution.output_artifact_id).state, Artifact.State.REJECTED)

    def test_transformation_records_are_tenant_scoped(self):
        proposal = self.create_approved_proposal()
        other_client = APIClient()
        other_client.force_authenticate(self.other_user)
        detail = other_client.get(f"/api/v1/transformations/{proposal.pk}/")
        listing = other_client.get(
            f"/api/v1/datasets/{self.dataset.pk}/versions/{self.source_version.pk}/transformations/"
        )
        self.assertEqual(detail.status_code, 404)
        self.assertEqual(listing.status_code, 404)

    def test_policy_revocation_after_queue_prevents_output(self):
        proposal = self.create_approved_proposal()
        grant = self.add_transform_grant()
        execution = queue_execution_for_test(proposal, self.member)
        change_grant_lifecycle(
            grant=grant, event_type=GrantEvent.EventType.REVOKED,
            actor=self.owner, reason="Authorization withdrawn before execution",
        )
        result = execute_transformation(execution_id=execution.pk)
        execution.refresh_from_db()
        self.assertEqual(result, "failed")
        self.assertEqual(execution.error_code, "policy_denied")
        self.assertIsNone(execution.output_version_id)
        self.assertEqual(self.dataset.versions.count(), 1)


def seed_transformation_fixture(case):
    """Create the exact trust-loop fixture shared by transformation tests."""
    case.owner = User.objects.create_user(username="transform-owner", password="test-password")
    case.admin = User.objects.create_user(username="transform-admin", password="test-password")
    case.member = User.objects.create_user(username="transform-member", password="test-password")
    case.other_user = User.objects.create_user(username="transform-other", password="test-password")
    case.organization = Organization.objects.create(name="Transform organization", slug="transform-org")
    case.other_organization = Organization.objects.create(name="Other organization", slug="transform-other-org")
    Membership.objects.create(organization=case.organization, user=case.owner, role=Membership.Role.OWNER)
    Membership.objects.create(organization=case.organization, user=case.admin, role=Membership.Role.ADMIN)
    Membership.objects.create(organization=case.organization, user=case.member, role=Membership.Role.MEMBER)
    Membership.objects.create(organization=case.other_organization, user=case.other_user, role=Membership.Role.OWNER)
    case.dataset = Dataset.objects.create(
        organization=case.organization, name="Duplicate sample", created_by=case.owner,
    )
    case.other_dataset = Dataset.objects.create(
        organization=case.other_organization, name="Private sample", created_by=case.other_user,
    )
    case.owner_client = APIClient()
    case.owner_client.force_authenticate(case.owner)
    case.member_client = APIClient()
    case.member_client.force_authenticate(case.member)

    case.source_bytes = b"id,value\n1,alpha\n2,beta\n2,beta\n"
    case.source_version = DatasetVersion.objects.create(
        dataset=case.dataset, version_number=1, label="source", created_by=case.member,
        checksum_sha256=hashlib.sha256(case.source_bytes).hexdigest(), byte_size=len(case.source_bytes),
    )
    case.source_artifact = Artifact(
        dataset_version=case.source_version, original_filename="source.csv",
        detected_format="csv", checksum_sha256=hashlib.sha256(case.source_bytes).hexdigest(),
        byte_size=len(case.source_bytes), state=Artifact.State.QUARANTINED,
    )
    case.source_artifact.file.save(
        "source.csv", SimpleUploadedFile("source.csv", case.source_bytes), save=False,
    )
    case.source_artifact.save()
    scanner = MagicMock()
    scanner.scan_stream.return_value = {
        "result": "clean", "response": "stream: OK", "bytes_scanned": len(case.source_bytes),
    }
    scanner.version.return_value = "test scanner 1"
    process_artifact(case.source_artifact.pk, scanner=scanner)
    case.source_artifact.refresh_from_db()
    case.source_inspection = InspectionRun.objects.create(
        organization=case.organization, dataset_version=case.source_version,
        artifact=case.source_artifact, requested_by=case.member,
        config={"max_bytes": 20 * 1024 * 1024, "max_records": 25_000},
        artifact_storage_key=case.source_artifact.file.name,
        artifact_checksum_sha256=case.source_artifact.checksum_sha256,
        artifact_byte_size=case.source_artifact.byte_size,
    )
    execute_inspection(case.source_inspection)
    case.source_inspection.refresh_from_db()
    case.duplicate_finding = case.source_inspection.findings.get(code="quality.duplicate_rows")
    case.evidence = EvidenceItem.objects.create(
        organization=case.organization, dataset=case.dataset, dataset_version=case.source_version,
        kind=EvidenceItem.Kind.REVIEW_NOTE, title="Duplicate review", description="Reviewed duplicate rows.",
        created_by=case.member,
    )


def clean_transformation_fixture(case):
    for artifact in Artifact.objects.all():
        if artifact.file and artifact.file.name:
            artifact.file.storage.delete(artifact.file.name)
    for storage_object in TransformationStorageObject.objects.exclude(
        state=TransformationStorageObject.State.REFERENCED
    ):
        if quarantine_storage.exists(storage_object.storage_key):
            quarantine_storage.delete(storage_object.storage_key)


def queue_execution_for_test(proposal, actor):
    from .services import queue_execution

    queued = queue_execution(proposal=proposal, actor=actor)
    return queued[0] if isinstance(queued, tuple) else queued


@unittest.skipUnless(connection.vendor == "postgresql", "PostgreSQL row-lock concurrency regression")
class TransformationRedriveConcurrencyTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        seed_transformation_fixture(self)

    def tearDown(self):
        clean_transformation_fixture(self)

    def create_proposal_api(self, *, client=None, finding_ids=None, evidence_ids=None, source_inspection=None):
        client = client or self.member_client
        return client.post(
            f"/api/v1/datasets/{self.dataset.pk}/versions/{self.source_version.pk}/transformations/",
            {
                "source_inspection": str((source_inspection or self.source_inspection).pk),
                "operation": "drop_exact_duplicate_rows",
                "parameters": {},
                "purpose": AccessGrant.Purpose.QUALITY,
                "finding_ids": finding_ids if finding_ids is not None else [str(self.duplicate_finding.pk)],
                "evidence_ids": evidence_ids if evidence_ids is not None else [str(self.evidence.pk)],
            },
            format="json",
        )

    def create_approved_proposal(self):
        response = self.create_proposal_api()
        self.assertEqual(response.status_code, 201, response.data)
        proposal_id = response.data["id"]
        decision = self.owner_client.post(
            f"/api/v1/transformations/{proposal_id}/decision/",
            {"decision": "approved", "rationale": "Exact duplicate rows reviewed."},
            format="json",
        )
        self.assertEqual(decision.status_code, 201, decision.data)
        return TransformationProposal.objects.get(pk=proposal_id)

    def add_transform_grant(self):
        grant = create_grant(
            organization=self.organization, actor=self.admin,
            dataset=self.dataset, dataset_version=self.source_version,
            subject_user=self.member, action=AccessGrant.Action.TRANSFORM,
            purpose=AccessGrant.Purpose.QUALITY, basis="Test authorization", evidence_item=self.evidence,
        )
        change_grant_lifecycle(
            grant=grant, event_type=GrantEvent.EventType.APPROVED,
            actor=self.owner, reason="Independent test approval",
        )
        return grant

    def create_dead_letter_event(self):
        proposal = self.create_approved_proposal()
        self.add_transform_grant()
        execution = queue_execution_for_test(proposal, self.member)
        event = TransformationOutboxEvent.objects.get(execution=execution)
        with patch(
            "apps.transformations.tasks.execute_transformation_task.apply_async",
            side_effect=RuntimeError("broker unavailable"),
        ):
            for _ in range(OUTBOX_MAX_ATTEMPTS):
                event.next_attempt_at = timezone.now() - timedelta(seconds=1)
                event.save(update_fields=["next_attempt_at"])
                dispatch_transformation_outbox_task.run()
                event.refresh_from_db()
        event.refresh_from_db()
        self.assertEqual(event.status, TransformationOutboxEvent.Status.DEAD)
        self.assertEqual(execution.state, TransformationExecution.State.QUEUED)
        return execution, event

    def test_concurrent_redrive_produces_single_success_and_single_audit(self):
        _, event = self.create_dead_letter_event()
        results = []
        errors = []
        barrier = threading.Barrier(2)

        def redrive():
            try:
                barrier.wait(timeout=5)
                results.append(redrive_transformation_outbox_event(
                    event_id=event.pk,
                    actor=self.owner,
                    reason="Concurrent operational redrive",
                ))
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=redrive) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)

        self.assertEqual(errors, [])
        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertEqual(sum(1 for result in results if result.ok), 1)
        self.assertEqual(sum(1 for result in results if not result.ok), 1)
        event.refresh_from_db()
        self.assertEqual(event.status, TransformationOutboxEvent.Status.PENDING)
        self.assertEqual(
            AuditEvent.objects.filter(
                event_type="transformation.outbox.redriven", target_id=str(event.pk)
            ).count(),
            1,
        )
