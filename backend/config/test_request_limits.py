import io
import json
from types import SimpleNamespace

from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase, override_settings
from rest_framework.exceptions import ParseError, ValidationError

from config.fields import BoundedJSONField
from config.middleware import RequestBodyLimitMiddleware
from config.parsers import BoundedJSONParser


class RequestBodyLimitMiddlewareTests(SimpleTestCase):
    @override_settings(SDIX_MAX_REQUEST_BODY_BYTES=32)
    def test_oversized_content_length_is_rejected_before_view(self):
        request = RequestFactory().generic("POST", "/api/", data=b"x")
        request.META["CONTENT_LENGTH"] = "33"
        called = []

        response = RequestBodyLimitMiddleware(
            lambda request: called.append(request) or HttpResponse("ok")
        )(request)

        self.assertEqual(response.status_code, 413)
        self.assertFalse(called)
        self.assertEqual(
            json.loads(response.content),
            {"detail": "Request body exceeds the configured limit."},
        )

    def test_invalid_and_negative_content_lengths_are_rejected(self):
        for value in ("invalid", "-1"):
            request = RequestFactory().generic("POST", "/api/", data=b"x")
            request.META["CONTENT_LENGTH"] = value
            response = RequestBodyLimitMiddleware(lambda request: HttpResponse("ok"))(
                request
            )
            self.assertEqual(response.status_code, 400)
            self.assertEqual(
                json.loads(response.content),
                {"detail": "Invalid request body length."},
            )

    @override_settings(SDIX_MAX_REQUEST_BODY_BYTES=32)
    def test_request_without_content_length_is_left_for_bounded_parser(self):
        request = RequestFactory().generic("POST", "/api/", data=b"x")
        request.META.pop("CONTENT_LENGTH", None)

        response = RequestBodyLimitMiddleware(lambda request: HttpResponse("ok"))(
            request
        )

        self.assertEqual(response.status_code, 200)


class BoundedJSONParserTests(SimpleTestCase):
    @staticmethod
    def _parse(body, *, content_length=None, stream=None):
        request = SimpleNamespace(
            META=(
                {"CONTENT_LENGTH": str(content_length)}
                if content_length is not None
                else {}
            )
        )
        return BoundedJSONParser().parse(
            stream if stream is not None else io.BytesIO(body),
            media_type="application/json",
            parser_context={"request": request, "encoding": "utf-8"},
        )

    @override_settings(SDIX_MAX_JSON_BODY_BYTES=7)
    def test_accepts_a_valid_json_body_at_the_limit(self):
        self.assertEqual(self._parse(b'{"x":1}', content_length=7), {"x": 1})

    @override_settings(SDIX_MAX_JSON_BODY_BYTES=7)
    def test_oversized_content_length_is_rejected_without_reading(self):
        class NoReadStream:
            def read(self, size=-1):
                raise AssertionError("oversized body must not be read")

        with self.assertRaises(ParseError):
            self._parse(b"", content_length=8, stream=NoReadStream())

    @override_settings(SDIX_MAX_JSON_BODY_BYTES=7)
    def test_oversized_body_without_content_length_is_rejected(self):
        with self.assertRaises(ParseError):
            self._parse(b'{"x":1} ')

    @override_settings(SDIX_MAX_JSON_BODY_BYTES=16)
    def test_malformed_and_truncated_json_return_parse_errors(self):
        with self.assertRaises(ParseError):
            self._parse(b'{"x":}', content_length=6)
        with self.assertRaises(ParseError):
            self._parse(b'{"x":1}', content_length=8)

    @override_settings(
        SDIX_MAX_JSON_BODY_BYTES=4096,
        SDIX_MAX_JSON_NESTING_DEPTH=64,
    )
    def test_deeply_nested_json_returns_a_parse_error(self):
        body = b"[" * 1200 + b"0" + b"]" * 1200
        with self.assertRaises(ParseError):
            self._parse(body, content_length=len(body))

    @override_settings(SDIX_MAX_JSON_BODY_BYTES=16)
    def test_stream_read_failures_are_reported_as_parse_errors(self):
        class BrokenStream:
            def read(self, size=-1):
                raise OSError("private storage detail")

        with self.assertRaises(ParseError) as context:
            self._parse(b"", stream=BrokenStream())
        self.assertNotIn("private storage detail", str(context.exception))


class BoundedJSONFieldTests(SimpleTestCase):
    def test_byte_depth_container_and_string_limits_are_enforced(self):
        field = BoundedJSONField(
            max_bytes=24,
            max_nodes=10,
            max_depth=2,
            max_container_items=2,
            max_string_length=4,
            require_object=True,
        )
        self.assertEqual(field.to_internal_value({"ok": "yes"}), {"ok": "yes"})

        for value in (
            {"longer": "yes"},
            {"ok": "value-too-long"},
            {"a": {"b": {"c": 1}}},
            {"a": [1, 2, 3]},
        ):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                field.to_internal_value(value)

    def test_non_finite_numbers_and_non_object_roots_are_rejected(self):
        object_field = BoundedJSONField(require_object=True)
        with self.assertRaises(ValidationError):
            object_field.to_internal_value({"value": float("nan")})
        with self.assertRaises(ValidationError):
            object_field.to_internal_value(["not", "an", "object"])