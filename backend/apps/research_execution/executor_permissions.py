from rest_framework.permissions import BasePermission
from .attempt_models import ExecutorCredential


class IsAuthenticatedExecutor(BasePermission):
    message = "A valid executor credential is required."

    def has_permission(self, request, view):
        return isinstance(request.user, ExecutorCredential) and request.user.is_valid
