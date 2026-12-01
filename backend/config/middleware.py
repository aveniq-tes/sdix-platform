"""Small, dependency-free security middleware for the SDIX API."""

from django.conf import settings
from django.http import JsonResponse

_BODY_METHODS = {'POST', 'PUT', 'PATCH'}
# Multipart framing (boundaries, part headers, form fields) on top of the file.
_MULTIPART_OVERHEAD_BYTES = 1024 * 1024


class RequestBodyLimitMiddleware:
    """Refuse oversized request bodies before they are read or parsed.

    Django's ``DATA_UPLOAD_MAX_MEMORY_SIZE`` does not cover DRF's streaming
    JSON parser, so without this a client could make the server buffer an
    arbitrarily large JSON document. The check uses the declared
    ``Content-Length``; a reverse proxy should enforce the same limit for
    chunked requests that omit it.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method in _BODY_METHODS:
            declared = request.META.get('CONTENT_LENGTH')
            if declared:
                try:
                    size = int(declared)
                except ValueError:
                    return JsonResponse({'detail': 'Invalid Content-Length header.'}, status=400)
                if size < 0:
                    return JsonResponse({'detail': 'Invalid Content-Length header.'}, status=400)
                content_type = (request.META.get('CONTENT_TYPE') or '').lower()
                if content_type.startswith('multipart/'):
                    limit = settings.SDIX_MAX_UPLOAD_BYTES + _MULTIPART_OVERHEAD_BYTES
                else:
                    limit = settings.SDIX_MAX_REQUEST_BODY_BYTES
                if size > limit:
                    return JsonResponse({'detail': 'Request body is too large.'}, status=413)
        return self.get_response(request)


class APIResponseHeadersMiddleware:
    """Add defensive headers to machine-readable (API and health) responses.

    These responses are tenant-private JSON: they must not be cached by shared
    proxies, rendered as documents, framed, or embedded cross-origin. The
    Django admin is deliberately excluded because it serves HTML and assets.
    """

    _PREFIXES = ('/api/', '/health/')
    _HEADERS = {
        'Cache-Control': 'no-store',
        'Content-Security-Policy': "default-src 'none'; frame-ancestors 'none'",
        'Permissions-Policy': 'camera=(), microphone=(), geolocation=()',
        'Cross-Origin-Resource-Policy': 'same-origin',
    }

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if request.path.startswith(self._PREFIXES):
            for header, value in self._HEADERS.items():
                response.headers.setdefault(header, value)
        return response
