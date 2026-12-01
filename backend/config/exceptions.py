"""API-wide exception handling."""

import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import status
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.response import Response
from rest_framework.serializers import as_serializer_error
from rest_framework.views import exception_handler as drf_exception_handler

logger = logging.getLogger(__name__)


def api_exception_handler(exc, context):
    """Turn client-caused failures that DRF does not handle into 4xx responses.

    * Django ``ValidationError`` raised by model ``clean()``/``save()`` guards
      (for example duplicate or immutable-record checks) is a client error,
      not a server fault.
    * Hostile JSON nesting makes the stdlib parser raise ``RecursionError``.

    Everything else falls through to DRF and, for genuine bugs, to Django's
    normal 500 handling so it is logged and reported.
    """
    if isinstance(exc, DjangoValidationError):
        exc = DRFValidationError(detail=as_serializer_error(exc))
    elif isinstance(exc, RecursionError):
        logger.warning('Rejected request body that is nested too deeply.')
        return Response(
            {'detail': 'Request body is nested too deeply.'},
            status=status.HTTP_400_BAD_REQUEST,
        )
    return drf_exception_handler(exc, context)
