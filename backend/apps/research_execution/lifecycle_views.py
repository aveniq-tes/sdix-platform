from rest_framework import permissions
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.authn.models import APIKey
from apps.authn.permissions import APIKeyScopePermission
from apps.audit.services import record_event
from apps.organizations.models import Membership
from apps.projects.models import ResearchProject
from .models import ResearchExecution
from .executor_auth import ExecutorAuthentication
from .executor_permissions import IsAuthenticatedExecutor
from .lifecycle_services import start_attempt, finish_attempt, acknowledge_cancel, request_cancel


class ExecutorStartView(APIView):
    authentication_classes = [ExecutorAuthentication]
    permission_classes = [IsAuthenticatedExecutor]

    def post(self, request, attempt_id):
        result = start_attempt(request.user, attempt_id, request.data.get("lease_token", ""))
        return Response({"attempt_id": str(result.pk), "state": result.state}, status=200)


class ExecutorFinishView(APIView):
    authentication_classes = [ExecutorAuthentication]
    permission_classes = [IsAuthenticatedExecutor]

    def post(self, request, attempt_id):
        result = finish_attempt(
            request.user, attempt_id, request.data.get("lease_token", ""),
            outcome=request.data.get("outcome", ""),
            output_manifest=request.data.get("output_manifest", {}),
            error_code=request.data.get("error_code", ""),
        )
        return Response({"attempt_id": str(result.pk), "state": result.state}, status=200)


class ExecutorCancelAckView(APIView):
    authentication_classes = [ExecutorAuthentication]
    permission_classes = [IsAuthenticatedExecutor]

    def post(self, request, attempt_id):
        result = acknowledge_cancel(request.user, attempt_id, request.data.get("lease_token", ""))
        return Response({"attempt_id": str(result.pk), "state": result.state}, status=200)


class CancelResearchExecutionView(APIView):
    permission_classes = [permissions.IsAuthenticated, APIKeyScopePermission]
    required_scopes = {"POST": ["projects.write"]}

    def post(self, request, project_id, execution_id):
        projects = ResearchProject.objects.filter(
            pk=project_id, organization__memberships__user=request.user,
            organization__memberships__is_active=True,
        ).select_related("organization")
        if isinstance(request.auth, APIKey):
            projects = projects.filter(organization_id=request.auth.organization_id)
        project = projects.first()
        if project is None:
            raise NotFound("Research project not found.")
        membership = Membership.objects.filter(
            organization=project.organization, user=request.user, is_active=True,
        ).first()
        if membership is None or membership.role == Membership.Role.AUDITOR:
            raise PermissionDenied("This membership cannot cancel executions.")
        execution = ResearchExecution.objects.filter(project=project, pk=execution_id).first()
        if execution is None:
            raise NotFound("Research execution not found.")
        result = request_cancel(execution.pk, request.user)
        record_event(
            organization=project.organization, actor=request.user,
            event_type="research_execution.cancel_requested",
            target_type="research_execution", target_id=result.pk, request=request,
            metadata={"state": result.state},
        )
        return Response({"execution_id": str(result.pk), "state": result.state}, status=200)
