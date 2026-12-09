from django.db import transaction
from rest_framework import permissions
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.exceptions import NotFound, PermissionDenied

from apps.authn.models import APIKey
from apps.authn.permissions import APIKeyScopePermission
from apps.audit.services import record_event
from apps.organizations.models import Membership
from apps.projects.models import ResearchProject
from .models import ResearchExecution
from .serializers import ExecutionQueueRequestSerializer
from .services import queue_execution


class QueueResearchExecutionView(APIView):
    permission_classes = [permissions.IsAuthenticated, APIKeyScopePermission]
    required_scopes = {"POST": ["projects.write"]}

    @transaction.atomic
    def post(self, request, project_id, execution_id):
        projects = ResearchProject.objects.filter(
            pk=project_id,
            organization__memberships__user=request.user,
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
            raise PermissionDenied("This membership cannot queue executions.")
        execution = ResearchExecution.objects.filter(project=project, pk=execution_id).first()
        if execution is None:
            raise NotFound("Research execution not found.")
        serializer = ExecutionQueueRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        queued, attempt = queue_execution(
            execution.pk,
            request.user,
            purpose=serializer.validated_data["purpose"],
            request=request,
        )
        record_event(
            organization=project.organization,
            actor=request.user,
            event_type="research_execution.queued",
            target_type="research_execution",
            target_id=queued.pk,
            request=request,
            metadata={"attempt_id": str(attempt.pk), "attempt_number": attempt.attempt_number},
        )
        return Response({
            "execution_id": str(queued.pk),
            "state": queued.state,
            "attempt_id": str(attempt.pk),
            "attempt_number": attempt.attempt_number,
            "attempt_state": attempt.state,
            "dispatch_status": "not_dispatched",
        }, status=202)
