from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from .executor_auth import ExecutorAuthentication
from .executor_permissions import IsAuthenticatedExecutor
from .executor_services import claim_next_attempt, heartbeat_attempt


class ExecutorClaimView(APIView):
    authentication_classes = [ExecutorAuthentication]
    permission_classes = [IsAuthenticatedExecutor]

    def post(self, request):
        lease_seconds = request.data.get("lease_seconds", 120)
        try:
            lease_seconds = int(lease_seconds)
        except (TypeError, ValueError):
            return Response({"detail": "lease_seconds must be an integer."}, status=400)
        claimed = claim_next_attempt(request.user, lease_seconds=lease_seconds)
        if claimed is None:
            return Response({"status": "no_work"}, status=status.HTTP_204_NO_CONTENT)
        return Response(claimed, status=status.HTTP_200_OK)


class ExecutorHeartbeatView(APIView):
    authentication_classes = [ExecutorAuthentication]
    permission_classes = [IsAuthenticatedExecutor]

    def post(self, request, attempt_id):
        token = request.data.get("lease_token", "")
        lease_seconds = request.data.get("lease_seconds", 120)
        try:
            lease_seconds = int(lease_seconds)
        except (TypeError, ValueError):
            return Response({"detail": "lease_seconds must be an integer."}, status=400)
        result = heartbeat_attempt(request.user, attempt_id, token, lease_seconds=lease_seconds)
        return Response(result, status=200)
