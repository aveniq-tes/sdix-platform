import io

from django.conf import settings
from rest_framework.exceptions import ParseError
from rest_framework.parsers import JSONParser


class BoundedJSONParser(JSONParser):
    """Parse JSON without buffering more than the configured request limit."""

    READ_CHUNK_BYTES = 64 * 1024

    @staticmethod
    def _validate_depth(body, max_depth):
        depth = 0
        in_string = False
        escaped = False
        for byte in body:
            if in_string:
                if escaped:
                    escaped = False
                elif byte == ord("\\"):
                    escaped = True
                elif byte == ord('"'):
                    in_string = False
                continue

            if byte == ord('"'):
                in_string = True
            elif byte in (ord("{"), ord("[")):
                depth += 1
                if depth > max_depth:
                    raise ParseError("JSON structure exceeds the configured depth limit.")
            elif byte in (ord("}"), ord("]")):
                depth -= 1

    def parse(self, stream, media_type=None, parser_context=None):
        parser_context = parser_context or {}
        request = parser_context.get("request")
        value = request.META.get("CONTENT_LENGTH", "") if request else ""
        raw_content_length = str(value).strip() if value is not None else ""
        content_length = None
        if raw_content_length:
            try:
                content_length = int(raw_content_length)
            except (TypeError, ValueError):
                raise ParseError("Invalid JSON request body.") from None
            if content_length < 0 or content_length > settings.SDIX_MAX_JSON_BODY_BYTES:
                raise ParseError("JSON request body exceeds the configured limit.")

        limit = settings.SDIX_MAX_JSON_BODY_BYTES
        body = bytearray()
        try:
            while len(body) <= limit:
                remaining = limit + 1 - len(body)
                chunk = stream.read(min(self.READ_CHUNK_BYTES, remaining))
                if not chunk:
                    break
                body.extend(chunk)
                if len(body) > limit:
                    raise ParseError("JSON request body exceeds the configured limit.")
        except ParseError:
            raise
        except (OSError, TypeError, ValueError):
            raise ParseError("Invalid JSON request body.") from None

        if content_length is not None and len(body) != content_length:
            raise ParseError("Invalid JSON request body.")
        self._validate_depth(body, settings.SDIX_MAX_JSON_NESTING_DEPTH)

        try:
            return super().parse(io.BytesIO(body), media_type, parser_context)
        except ParseError:
            raise
        except (RecursionError, TypeError, ValueError, UnicodeDecodeError):
            raise ParseError("Invalid JSON request body.") from None