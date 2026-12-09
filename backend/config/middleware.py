from django.conf import settings
from django.http import JsonResponse


class RequestBodyLimitMiddleware:
    """Reject requests with oversized or malformed Content-Length headers early."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        value = request.META.get("CONTENT_LENGTH", "")
        raw_content_length = str(value).strip() if value is not None else ""
        if raw_content_length:
            try:
                content_length = int(raw_content_length)
            except (TypeError, ValueError):
                return JsonResponse(
                    {"detail": "Invalid request body length."}, status=400
                )
            if content_length < 0:
                return JsonResponse(
                    {"detail": "Invalid request body length."}, status=400
                )
            if content_length > settings.SDIX_MAX_REQUEST_BODY_BYTES:
                return JsonResponse(
                    {"detail": "Request body exceeds the configured limit."},
                    status=413,
                )
        return self.get_response(request)