"""API-wide exception handling."""

import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import status
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler

logger = logging.getLogger(__name__)


def _django_validation_detail(exc):
    """Convert Django's ValidationError shapes into DRF-compatible detail."""
    if hasattr(exc, "message_dict"):
        return {field: list(messages) for field, messages in exc.message_dict.items()}
    return {"detail": list(exc.messages)}


def api_exception_handler(exc, context):
    """Convert expected client failures to 4xx without hiding unexpected bugs."""
    if isinstance(exc, DjangoValidationError):
        exc = DRFValidationError(detail=_django_validation_detail(exc))
    elif isinstance(exc, RecursionError):
        logger.warning("Rejected request body that is nested too deeply.")
        return Response(
            {"detail": "Request body is nested too deeply."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    return drf_exception_handler(exc, context)
