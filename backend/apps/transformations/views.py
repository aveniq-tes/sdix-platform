from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import permissions, status
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.authn.models import APIKey
from apps.authn.permissions import APIKeyScopePermission
from apps.datasets.models import Dataset, DatasetVersion
from apps.evidence.models import EvidenceItem
from apps.inspection.models import Finding, InspectionRun
from apps.organizations.models import Membership

from .models import (
    TransformationApproval,
    TransformationExecution,
    TransformationOutboxEvent,
    TransformationProposal,
)
from .serializers import (
    TransformationApprovalSerializer,
    TransformationDecisionSerializer,
    TransformationExecutionSerializer,
    TransformationOutboxRedriveSerializer,
    TransformationProposalCreateSerializer,
    TransformationProposalSerializer,
    TransformationVerificationSerializer,
)
from .services import (
    TransformationError,
    complete_verification,
    create_proposal,
    decide_proposal,
    queue_execution,
)
from .tasks import redrive_transformation_outbox_event

ADMIN_ROLES = {Membership.Role.OWNER, Membership.Role.ADMIN}


def _dataset_for_request(request, dataset_id):
    datasets = Dataset.objects.filter(
        pk=dataset_id,
        organization__memberships__user=request.user,
        organization__memberships__is_active=True,
    )
    if isinstance(request.auth, APIKey):
        datasets = datasets.filter(organization_id=request.auth.organization_id)
    dataset = datasets.select_related("organization").distinct().first()
    if dataset is None:
        raise NotFound("Dataset not found.")
    return dataset


def _membership(dataset, user):
    return Membership.objects.filter(
        organization=dataset.organization,
        user=user,
        is_active=True,
    ).first()


def _proposal_for_request(request, proposal_id):
    proposals = TransformationProposal.objects.filter(
        pk=proposal_id,
        organization__memberships__user=request.user,
        organization__memberships__is_active=True,
    ).select_related(
        "organization", "dataset", "source_version", "source_inspection", "source_artifact", "created_by"
    )
    if isinstance(request.auth, APIKey):
        proposals = proposals.filter(organization_id=request.auth.organization_id)
    proposal = proposals.distinct().first()
    if proposal is None:
        raise NotFound("Transformation proposal not found.")
    return proposal


def _service_error(exc):
    if isinstance(exc, DjangoValidationError):
        return Response({"detail": "The transformation request violates a lifecycle rule."}, status=400)
    if not isinstance(exc, TransformationError):
        raise exc
    if exc.code in {"approval_required", "unauthorized_transformation", "policy_denied"}:
        return Response(
            {"code": exc.code, "detail": "The transformation is not authorized."},
            status=403,
        )
    conflict_codes = {
        "proposal_not_decidable", "proposal_already_decided", "proposal_not_executable",
        "execution_already_exists", "execution_not_succeeded", "output_scan_not_clean",
        "output_inspection_not_completed",
    }
    return Response(
        {"code": exc.code, "detail": "The transformation lifecycle precondition was not met."},
        status=409 if exc.code in conflict_codes else 400,
    )


class DatasetVersionTransformationListCreateView(APIView):
    permission_classes = [permissions.IsAuthenticated, APIKeyScopePermission]
    required_scopes = {"GET": ["transformations.read"], "POST": ["transformations.write"]}

    def _version(self, request, dataset_id, version_id):
        dataset = _dataset_for_request(request, dataset_id)
        version = DatasetVersion.objects.filter(pk=version_id, dataset=dataset).first()
        if version is None:
            raise NotFound("Dataset version not found.")
        return dataset, version

    def get(self, request, dataset_id, version_id):
        dataset, version = self._version(request, dataset_id, version_id)
        proposals = TransformationProposal.objects.filter(
            organization=dataset.organization, source_version=version
        ).order_by("-created_at")
        return Response(TransformationProposalSerializer(proposals, many=True).data)

    def post(self, request, dataset_id, version_id):
        dataset, version = self._version(request, dataset_id, version_id)
        membership = _membership(dataset, request.user)
        if membership is None or membership.role == Membership.Role.AUDITOR:
            raise PermissionDenied("Read-only membership cannot propose transformations.")

        serializer = TransformationProposalCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        values = serializer.validated_data
        inspection = InspectionRun.objects.filter(
            pk=values["source_inspection"],
            organization=dataset.organization,
            dataset_version=version,
            state=InspectionRun.State.COMPLETED,
        ).select_related("artifact").first()
        if inspection is None:
            raise NotFound("Completed inspection for this dataset version not found.")
        artifact = inspection.artifact
        finding_ids = values["finding_ids"]
        findings = list(Finding.objects.filter(run=inspection, pk__in=finding_ids))
        if len(findings) != len(finding_ids):
            return Response({"detail": "Each finding must belong to the selected inspection."}, status=400)
        if not any(finding.code == "quality.duplicate_rows" for finding in findings):
            return Response(
                {"detail": "At least one exact duplicate-row finding is required."}, status=400
            )
        evidence_ids = values.get("evidence_ids", [])
        evidence = list(EvidenceItem.objects.filter(
            pk__in=evidence_ids,
            organization=dataset.organization,
        ))
        if len(evidence) != len(evidence_ids):
            raise NotFound("One or more evidence items are outside this organization.")
        for item in evidence:
            if item.dataset_id and item.dataset_id != dataset.pk:
                raise NotFound("One or more evidence items are outside this dataset.")
            if item.dataset_version_id and item.dataset_version_id != version.pk:
                raise NotFound("One or more evidence items are outside this version.")
        try:
            proposal = create_proposal(
                organization=dataset.organization,
                dataset=dataset,
                source_version=version,
                source_inspection=inspection,
                source_artifact=artifact,
                actor=request.user,
                findings=findings,
                evidence=evidence,
                purpose=values["purpose"],
            )
        except (TransformationError, DjangoValidationError) as exc:
            return _service_error(exc)
        return Response(TransformationProposalSerializer(proposal).data, status=status.HTTP_201_CREATED)


class TransformationProposalDetailView(APIView):
    permission_classes = [permissions.IsAuthenticated, APIKeyScopePermission]
    required_scopes = {"GET": ["transformations.read"]}

    def get(self, request, proposal_id):
        proposal = _proposal_for_request(request, proposal_id)
        return Response(TransformationProposalSerializer(proposal).data)


class TransformationDecisionView(APIView):
    permission_classes = [permissions.IsAuthenticated, APIKeyScopePermission]
    required_scopes = {"POST": ["transformations.approve"]}

    def post(self, request, proposal_id):
        proposal = _proposal_for_request(request, proposal_id)
        membership = _membership(proposal.dataset, request.user)
        if membership is None or membership.role not in ADMIN_ROLES:
            raise PermissionDenied("Only organization owners/admins can decide transformations.")
        serializer = TransformationDecisionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            approval = decide_proposal(
                proposal=proposal,
                actor=request.user,
                decision=serializer.validated_data["decision"],
                rationale=serializer.validated_data["rationale"],
                request=request,
            )
        except (TransformationError, DjangoValidationError) as exc:
            return _service_error(exc)
        return Response(TransformationApprovalSerializer(approval).data, status=status.HTTP_201_CREATED)


class TransformationExecutionCreateView(APIView):
    permission_classes = [permissions.IsAuthenticated, APIKeyScopePermission]
    required_scopes = {"POST": ["transformations.execute"]}

    def post(self, request, proposal_id):
        proposal = _proposal_for_request(request, proposal_id)
        membership = _membership(proposal.dataset, request.user)
        if membership is None or membership.role == Membership.Role.AUDITOR:
            raise PermissionDenied("Read-only membership cannot execute transformations.")
        try:
            execution, decision = queue_execution(
                proposal=proposal,
                actor=request.user,
                request=request,
            )
        except (TransformationError, DjangoValidationError) as exc:
            return _service_error(exc)
        if not decision.allowed:
            # Return a normal response so the denied PolicyDecision and its
            # audit event commit instead of being rolled back by an exception.
            return Response(
                {"code": decision.reason_code, "detail": "Current policy does not authorize this transformation."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return Response(TransformationExecutionSerializer(execution).data, status=status.HTTP_202_ACCEPTED)


class TransformationExecutionDetailView(APIView):
    permission_classes = [permissions.IsAuthenticated, APIKeyScopePermission]
    required_scopes = {"GET": ["transformations.read"]}

    def get(self, request, execution_id):
        executions = TransformationExecution.objects.filter(
            pk=execution_id,
            proposal__organization__memberships__user=request.user,
            proposal__organization__memberships__is_active=True,
        ).select_related("proposal__organization")
        if isinstance(request.auth, APIKey):
            executions = executions.filter(proposal__organization_id=request.auth.organization_id)
        execution = executions.distinct().first()
        if execution is None:
            raise NotFound("Transformation execution not found.")
        return Response(TransformationExecutionSerializer(execution).data)


class TransformationVerificationView(APIView):
    permission_classes = [permissions.IsAuthenticated, APIKeyScopePermission]
    required_scopes = {"POST": ["transformations.verify"]}

    def post(self, request, execution_id):
        executions = TransformationExecution.objects.filter(
            pk=execution_id,
            proposal__organization__memberships__user=request.user,
            proposal__organization__memberships__is_active=True,
        ).select_related("proposal__dataset", "proposal__organization")
        if isinstance(request.auth, APIKey):
            executions = executions.filter(proposal__organization_id=request.auth.organization_id)
        execution = executions.distinct().first()
        if execution is None:
            raise NotFound("Transformation execution not found.")
        membership = _membership(execution.proposal.dataset, request.user)
        if membership is None or membership.role not in ADMIN_ROLES:
            raise PermissionDenied("Only organization owners/admins can finalize transformation verification.")
        try:
            verification = complete_verification(execution=execution, actor=request.user, request=request)
        except (TransformationError, DjangoValidationError) as exc:
            return _service_error(exc)
        return Response(TransformationVerificationSerializer(verification).data)


class TransformationOutboxRedriveView(APIView):
    """Owner/admin operational redrive for eligible dead-lettered events."""

    permission_classes = [permissions.IsAuthenticated, APIKeyScopePermission]
    required_scopes = {"POST": ["transformations.redrive"]}

    def post(self, request, event_id):
        events = TransformationOutboxEvent.objects.filter(
            pk=event_id,
            execution__proposal__organization__memberships__user=request.user,
            execution__proposal__organization__memberships__is_active=True,
        ).select_related(
            "execution__proposal__organization", "execution__requested_by",
        )
        if isinstance(request.auth, APIKey):
            events = events.filter(
                execution__proposal__organization_id=request.auth.organization_id
            )
        event = events.distinct().first()
        if event is None:
            raise NotFound("Transformation outbox event not found.")
        organization = event.execution.proposal.organization
        membership = Membership.objects.filter(
            organization=organization,
            user=request.user,
            is_active=True,
        ).first()
        if membership is None or membership.role not in ADMIN_ROLES:
            raise PermissionDenied("Only organization owners/admins can redrive dead-lettered events.")

        serializer = TransformationOutboxRedriveSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        result = redrive_transformation_outbox_event(
            event_id=event.pk,
            actor=request.user,
            reason=serializer.validated_data["reason"],
            request=request,
        )
        payload = {
            "event_id": str(result.event_id) if result.event_id else None,
            "execution_id": str(result.execution_id) if result.execution_id else None,
            "event_status": result.event_status,
            "execution_state": result.execution_state,
            "redriven": result.ok,
            "code": result.code,
        }
        if result.ok:
            return Response(payload, status=status.HTTP_200_OK)
        if result.code == "event_not_found":
            raise NotFound("Transformation outbox event not found.")
        if result.code == "owner_or_admin_required":
            raise PermissionDenied("Only organization owners/admins can redrive dead-lettered events.")
        if result.code == "redrive_reason_required":
            return Response(payload, status=status.HTTP_400_BAD_REQUEST)
        return Response(payload, status=status.HTTP_409_CONFLICT)
