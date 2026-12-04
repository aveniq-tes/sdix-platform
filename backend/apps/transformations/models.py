import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from apps.policy.models import AccessGrant


class TransformationProposal(models.Model):
    class Operation(models.TextChoices):
        DROP_EXACT_DUPLICATE_ROWS = "drop_exact_duplicate_rows", "Drop exact duplicate rows"

    class Risk(models.TextChoices):
        MEDIUM = "medium", "Medium"

    class Status(models.TextChoices):
        PROPOSED = "proposed", "Proposed"
        WITHDRAWN = "withdrawn", "Withdrawn"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        "organizations.Organization", on_delete=models.PROTECT, related_name="transformation_proposals"
    )
    dataset = models.ForeignKey(
        "datasets.Dataset", on_delete=models.PROTECT, related_name="transformation_proposals"
    )
    source_version = models.ForeignKey(
        "datasets.DatasetVersion", on_delete=models.PROTECT, related_name="transformation_proposals"
    )
    source_inspection = models.ForeignKey(
        "inspection.InspectionRun", on_delete=models.PROTECT, related_name="transformation_proposals"
    )
    source_artifact = models.ForeignKey(
        "intake.Artifact", on_delete=models.PROTECT, related_name="transformation_proposals"
    )
    source_storage_key = models.CharField(max_length=512, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="sdix_transformation_proposals"
    )
    findings = models.ManyToManyField("inspection.Finding", related_name="transformation_proposals")
    evidence = models.ManyToManyField("evidence.EvidenceItem", related_name="transformation_proposals")
    links_sealed = models.BooleanField(default=False)
    operation = models.CharField(max_length=48, choices=Operation.choices)
    parameters = models.JSONField(default=dict, blank=True)
    target_scope = models.JSONField(default=dict, blank=True)
    purpose = models.CharField(max_length=32)
    risk = models.CharField(max_length=12, choices=Risk.choices)
    source_checksum_sha256 = models.CharField(max_length=64)
    operation_sha256 = models.CharField(max_length=64)
    preview_sha256 = models.CharField(max_length=64)
    preview = models.JSONField(default=dict)
    impact = models.JSONField(default=dict)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PROPOSED)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["organization", "created_at"], name="transform_org_created_idx")]

    def clean(self):
        errors = {}
        if self.dataset_id and self.organization_id and self.dataset.organization_id != self.organization_id:
            errors["organization"] = "Proposal organization must own the dataset."
        if self.source_version_id and self.dataset_id and self.source_version.dataset_id != self.dataset_id:
            errors["source_version"] = "Source version must belong to the selected dataset."
        if self.source_inspection_id and self.source_version_id:
            if self.source_inspection.dataset_version_id != self.source_version_id:
                errors["source_inspection"] = "Inspection must cover the exact source version."
            if self.source_artifact_id and self.source_inspection.artifact_id != self.source_artifact_id:
                errors["source_artifact"] = "Source artifact must be the one inspected."
            if self.source_inspection.state != "completed":
                errors["source_inspection"] = "A completed inspection is required."
        if self.source_artifact_id and self.source_version_id:
            if self.source_artifact.dataset_version_id != self.source_version_id:
                errors["source_artifact"] = "Artifact must belong to the exact source version."
            if self.source_artifact.state != "clean":
                errors["source_artifact"] = "A scanner-clean artifact is required."
        if not self.source_storage_key:
            errors["source_storage_key"] = "The verified source storage key is required."
        if self.operation != self.Operation.DROP_EXACT_DUPLICATE_ROWS:
            errors["operation"] = "Unsupported transformation operation."
        if self.purpose not in AccessGrant.Purpose.values:
            errors["purpose"] = "Unknown transformation purpose."
        if self.parameters:
            errors["parameters"] = "This operation does not accept parameters."
        if self.target_scope != {"kind": "entire_dataset"}:
            errors["target_scope"] = "Only the entire dataset scope is supported."
        if self.risk != self.Risk.MEDIUM:
            errors["risk"] = "Risk classification is determined by the operation."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self._state.adding:
            self.full_clean()
        else:
            previous = type(self).objects.filter(pk=self.pk).first()
            if previous is None:
                raise ValidationError("Transformation proposal does not exist.")
            immutable = [
                "organization_id", "dataset_id", "source_version_id", "source_inspection_id",
                "source_artifact_id", "created_by_id", "operation", "parameters", "target_scope", "purpose", "risk",
                "source_storage_key", "source_checksum_sha256", "operation_sha256", "preview_sha256", "preview", "impact", "created_at",
            ]
            if any(getattr(previous, field) != getattr(self, field) for field in immutable):
                raise ValidationError("Proposal inputs are immutable.")
            if previous.status != self.status and not (
                previous.status == self.Status.PROPOSED and self.status == self.Status.WITHDRAWN
            ):
                raise ValidationError("Invalid proposal state transition.")
            if previous.links_sealed and not self.links_sealed:
                raise ValidationError("Proposal evidence links cannot be unlocked.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Transformation proposals are retained.")


class TransformationApproval(models.Model):
    class Decision(models.TextChoices):
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    proposal = models.OneToOneField(
        TransformationProposal, on_delete=models.PROTECT, related_name="approval"
    )
    decision = models.CharField(max_length=12, choices=Decision.choices)
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="sdix_transformation_reviews"
    )
    rationale = models.TextField(max_length=3000)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("Transformation approvals are append-only.")
        from apps.organizations.models import Membership

        if self.reviewer_id == self.proposal.created_by_id:
            raise ValidationError("The proposer cannot approve or reject their own proposal.")
        if not Membership.objects.filter(
            organization=self.proposal.organization,
            user=self.reviewer,
            is_active=True,
            role__in=[Membership.Role.OWNER, Membership.Role.ADMIN],
        ).exists():
            raise ValidationError("An active organization owner or admin must decide the proposal.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Transformation approvals are append-only.")


class TransformationExecution(models.Model):
    class State(models.TextChoices):
        QUEUED = "queued", "Queued"
        RUNNING = "running", "Running"
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    proposal = models.OneToOneField(
        TransformationProposal, on_delete=models.PROTECT, related_name="execution"
    )
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="sdix_transformations_requested"
    )
    policy_decision = models.ForeignKey(
        "policy.PolicyDecision", on_delete=models.PROTECT, related_name="transformation_executions"
    )
    execution_policy_decision = models.ForeignKey(
        "policy.PolicyDecision", on_delete=models.PROTECT, null=True, blank=True,
        related_name="transformation_final_executions",
    )
    state = models.CharField(max_length=12, choices=State.choices, default=State.QUEUED)
    attempt_count = models.PositiveSmallIntegerField(default=0)
    lease_token = models.UUIDField(null=True, blank=True)
    lease_expires_at = models.DateTimeField(null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    error_code = models.CharField(max_length=80, blank=True)
    output_version = models.OneToOneField(
        "datasets.DatasetVersion", on_delete=models.PROTECT, null=True, blank=True,
        related_name="source_transformation_execution",
    )
    output_artifact = models.OneToOneField(
        "intake.Artifact", on_delete=models.PROTECT, null=True, blank=True,
        related_name="source_transformation_execution",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["state", "created_at"], name="transform_exec_state_idx")]

    def save(self, *args, **kwargs):
        if self._state.adding:
            if self.proposal.organization_id != self.proposal.dataset.organization_id:
                raise ValidationError("Execution proposal must be tenant-scoped.")
            if self.policy_decision.organization_id != self.proposal.organization_id or (
                self.policy_decision.dataset_id != self.proposal.dataset_id
                or self.policy_decision.dataset_version_id != self.proposal.source_version_id
                or self.policy_decision.action != "dataset.transform"
                or self.policy_decision.purpose != self.proposal.purpose
                or not self.policy_decision.allowed
                or self.policy_decision.subject_id != self.requested_by_id
            ):
                raise ValidationError("An allowed source-version transformation policy decision is required.")
            if not hasattr(self.proposal, "approval") or self.proposal.approval.decision != TransformationApproval.Decision.APPROVED:
                raise ValidationError("An independent approval is required before execution.")
        else:
            old = type(self).objects.filter(pk=self.pk).first()
            if old is None:
                raise ValidationError("Transformation execution does not exist.")
            immutable = ["proposal_id", "requested_by_id", "policy_decision_id", "created_at"]
            if any(getattr(old, field) != getattr(self, field) for field in immutable):
                raise ValidationError("Transformation execution identity is immutable.")
            if self.execution_policy_decision_id and (
                self.execution_policy_decision.organization_id != self.proposal.organization_id
                or self.execution_policy_decision.dataset_id != self.proposal.dataset_id
                or self.execution_policy_decision.dataset_version_id != self.proposal.source_version_id
                or self.execution_policy_decision.action != "dataset.transform"
                or self.execution_policy_decision.purpose != self.proposal.purpose
                or self.execution_policy_decision.subject_id != self.requested_by_id
            ):
                raise ValidationError("Final policy decision must match the execution scope and actor.")
            transitions = {
                self.State.QUEUED: {self.State.RUNNING, self.State.FAILED},
                self.State.RUNNING: {self.State.SUCCEEDED, self.State.FAILED},
                self.State.SUCCEEDED: set(),
                self.State.FAILED: set(),
            }
            if old.state != self.state and self.state not in transitions[old.state]:
                raise ValidationError("Invalid transformation execution transition.")
            if old.state in {self.State.SUCCEEDED, self.State.FAILED} and any(
                getattr(old, field) != getattr(self, field)
                for field in ["output_version_id", "output_artifact_id", "error_code", "finished_at", "lease_token", "lease_expires_at", "execution_policy_decision_id"]
            ):
                raise ValidationError("Terminal transformation execution records are immutable.")
            if self.state == self.State.SUCCEEDED:
                if not self.output_version_id or not self.output_artifact_id:
                    raise ValidationError("A successful execution must identify its output version and artifact.")
                if (
                    self.output_artifact.dataset_version_id != self.output_version_id
                    or self.output_artifact.checksum_sha256 != self.output_version.checksum_sha256
                    or self.output_artifact.byte_size != self.output_version.byte_size
                    or not self.output_artifact.file.name
                ):
                    raise ValidationError("Output artifact identity must match the exact output version.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Transformation execution records are retained.")


class TransformationVerification(models.Model):
    class State(models.TextChoices):
        PENDING = "pending", "Pending"
        RUNNING = "running", "Running"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    execution = models.OneToOneField(
        TransformationExecution, on_delete=models.PROTECT, related_name="verification"
    )
    state = models.CharField(max_length=12, choices=State.choices, default=State.PENDING)
    output_inspection = models.ForeignKey(
        "inspection.InspectionRun", on_delete=models.PROTECT, null=True, blank=True,
        related_name="transformation_verifications",
    )
    before_readiness = models.ForeignKey(
        "readiness.ReadinessAssessment", on_delete=models.PROTECT, related_name="transformation_before_verifications"
    )
    after_readiness = models.ForeignKey(
        "readiness.ReadinessAssessment", on_delete=models.PROTECT, null=True, blank=True,
        related_name="transformation_after_verifications",
    )
    passport = models.ForeignKey(
        "passport.PassportSnapshot", on_delete=models.PROTECT, null=True, blank=True,
        related_name="transformation_verifications",
    )
    comparison = models.JSONField(default=dict, blank=True)
    error_code = models.CharField(max_length=80, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def save(self, *args, **kwargs):
        if self._state.adding:
            if self.before_readiness.dataset_version_id != self.execution.proposal.source_version_id:
                raise ValidationError("Before assessment must cover the exact source version.")
            if self.before_readiness.organization_id != self.execution.proposal.organization_id:
                raise ValidationError("Before assessment must belong to the proposal organization.")
        else:
            old = type(self).objects.filter(pk=self.pk).first()
            if old is None:
                raise ValidationError("Transformation verification does not exist.")
            if old.execution_id != self.execution_id or old.before_readiness_id != self.before_readiness_id:
                raise ValidationError("Transformation verification identity is immutable.")
            if self.output_inspection_id and self.execution.output_version_id != self.output_inspection.dataset_version_id:
                raise ValidationError("Output inspection must cover the exact output version.")
            if self.output_inspection_id and (
                self.output_inspection.artifact_id != self.execution.output_artifact_id
                or self.output_inspection.artifact.file.name != self.execution.output_artifact.file.name
            ):
                raise ValidationError("Output inspection must cover the execution's exact output artifact.")
            if self.after_readiness_id and self.execution.output_version_id != self.after_readiness.dataset_version_id:
                raise ValidationError("After assessment must cover the exact output version.")
            if self.after_readiness_id:
                refs = self.after_readiness.snapshot.get("source_references", {})
                if (
                    refs.get("artifact", {}).get("id") != str(self.execution.output_artifact_id)
                    or not self.output_inspection_id
                    or refs.get("inspection_run", {}).get("id") != str(self.output_inspection_id)
                ):
                    raise ValidationError("After assessment must bind the exact output artifact and inspection.")
            if self.passport_id and self.execution.output_version_id != self.passport.dataset_version_id:
                raise ValidationError("Passport must cover the exact output version.")
            if self.passport_id:
                passport_content = self.passport.content
                if (
                    passport_content.get("security", {}).get("artifact_id") != str(self.execution.output_artifact_id)
                    or not self.output_inspection_id
                    or passport_content.get("inspection", {}).get("run_id") != str(self.output_inspection_id)
                ):
                    raise ValidationError("Passport must bind the exact output artifact and inspection.")
            allowed = {
                self.State.PENDING: {self.State.RUNNING, self.State.FAILED},
                self.State.RUNNING: {self.State.COMPLETED, self.State.FAILED},
                self.State.FAILED: {self.State.RUNNING},
                self.State.COMPLETED: set(),
            }
            if old.state != self.state and self.state not in allowed[old.state]:
                raise ValidationError("Invalid transformation verification transition.")
            if old.state == self.State.COMPLETED:
                raise ValidationError("Completed verification is immutable.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Transformation verification records are retained.")


class TransformationOutboxEvent(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        PUBLISHED = "published", "Published"
        CONSUMED = "consumed", "Consumed"
        DEAD = "dead", "Dead letter"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    execution = models.OneToOneField(
        TransformationExecution, on_delete=models.PROTECT, related_name="outbox_event"
    )
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    attempts = models.PositiveSmallIntegerField(default=0)
    publication_count = models.PositiveIntegerField(default=0)
    next_attempt_at = models.DateTimeField()
    published_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=240, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]
        indexes = [models.Index(fields=["status", "next_attempt_at"], name="transform_outbox_due_idx")]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            old = type(self).objects.filter(pk=self.pk).first()
            if old is None:
                raise ValidationError("Transformation outbox event does not exist.")
            if old.execution_id != self.execution_id:
                raise ValidationError("Transformation outbox identity is immutable.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Transformation outbox events are retained.")


class TransformationStorageObject(models.Model):
    class State(models.TextChoices):
        PREPARED = "prepared", "Prepared"
        STORED = "stored", "Stored"
        REFERENCED = "referenced", "Referenced"
        RECONCILED = "reconciled", "Reconciled"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    execution = models.ForeignKey(
        TransformationExecution, on_delete=models.PROTECT, related_name="storage_objects"
    )
    organization = models.ForeignKey(
        "organizations.Organization", on_delete=models.PROTECT, related_name="transformation_storage_objects"
    )
    attempt = models.PositiveSmallIntegerField()
    storage_key = models.CharField(max_length=512, unique=True)
    checksum_sha256 = models.CharField(max_length=64)
    byte_size = models.PositiveBigIntegerField()
    state = models.CharField(max_length=16, choices=State.choices, default=State.PREPARED)
    artifact = models.OneToOneField(
        "intake.Artifact", on_delete=models.PROTECT, null=True, blank=True,
        related_name="transformation_storage_object",
    )
    last_error = models.CharField(max_length=80, blank=True)
    reconciled_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["created_at"]
        constraints = [
            models.UniqueConstraint(fields=["execution", "attempt"], name="transform_storage_attempt_uniq"),
        ]
        indexes = [models.Index(fields=["state", "created_at"], name="transform_store_reconcile_idx")]

    def save(self, *args, **kwargs):
        if self._state.adding:
            if self.organization_id != self.execution.proposal.organization_id:
                raise ValidationError("Transformation storage objects must be organization-scoped.")
            if self.attempt != self.execution.attempt_count or self.state != self.State.PREPARED:
                raise ValidationError("Storage objects must begin as the current attempt's prepared candidate.")
            if self.artifact_id or self.reconciled_at:
                raise ValidationError("Prepared storage objects cannot already be referenced or reconciled.")
        else:
            old = type(self).objects.filter(pk=self.pk).first()
            if old is None:
                raise ValidationError("Transformation storage object does not exist.")
            immutable = ["execution_id", "organization_id", "attempt", "checksum_sha256", "byte_size", "created_at"]
            if any(getattr(old, field) != getattr(self, field) for field in immutable):
                raise ValidationError("Transformation storage object identity is immutable.")
            transitions = {
                self.State.PREPARED: {self.State.STORED, self.State.RECONCILED},
                self.State.STORED: {self.State.REFERENCED, self.State.RECONCILED},
                self.State.REFERENCED: set(),
                self.State.RECONCILED: set(),
            }
            if old.state != self.state and self.state not in transitions[old.state]:
                raise ValidationError("Invalid transformation storage lifecycle transition.")
            if old.storage_key != self.storage_key and not (
                old.state == self.State.PREPARED and self.state == self.State.STORED
            ):
                raise ValidationError("Stored object identity is immutable.")
            if self.state == self.State.REFERENCED:
                if not self.artifact_id or (
                    self.artifact.file.name != self.storage_key
                    or self.artifact.checksum_sha256 != self.checksum_sha256
                    or self.artifact.byte_size != self.byte_size
                    or self.artifact.dataset_version.dataset.organization_id != self.organization_id
                ):
                    raise ValidationError("Referenced artifact must match the stored object's identity.")
            elif self.artifact_id:
                raise ValidationError("Only referenced storage objects may link an artifact.")
            if self.state == self.State.RECONCILED and self.reconciled_at is None:
                raise ValidationError("Reconciled storage objects require a reconciliation timestamp.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Transformation storage lifecycle records are retained.")
