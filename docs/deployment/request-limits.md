# Request and upload limits

SDIX applies limits at the edge, Django request handling, DRF JSON parsing, and
the upload serializer. Keep all layers aligned when changing the configured
values.

## Application limits

The production example configures:

| Setting | Default | Scope |
| --- | ---: | --- |
| `SDIX_MAX_UPLOAD_BYTES` | 20 MiB | One uploaded artifact. |
| `SDIX_MAX_JSON_BODY_BYTES` | 1 MiB | Any DRF JSON request body. |
| `SDIX_MAX_REQUEST_BODY_BYTES` | 21 MiB | Entire HTTP request body, including multipart overhead. |

The total request limit must be at least the file upload limit and at least the
JSON limit. Django rejects oversized `Content-Length` requests before view
execution, bounds form parsing and file counts, and the DRF JSON parser reads in
64 KiB chunks up to the JSON cap even if `Content-Length` is absent. Upload
validation checks the individual file size before it is stored and rechecks
bytes while hashing.

Malformed lengths and invalid or deeply nested JSON receive controlled 400
responses; oversized bodies receive 413. Serializer fields additionally bound
their JSON byte size, nesting, item counts and string lengths. These limits are
resource safeguards, not replacements for authentication, authorization or
rate limiting.

## Reverse proxy limits

There is no reverse-proxy service in the repository's Docker Compose file.
Configure the actual ingress/load balancer in the deployment and reject bodies
larger than `SDIX_MAX_REQUEST_BODY_BYTES` before forwarding them. For the
default 21 MiB total limit, an Nginx server/location can use:

```nginx
client_max_body_size 21m;
client_body_timeout 60s;
```

For Apache, apply the equivalent byte limit at the virtual host or location:

```apache
LimitRequestBody 22020096
```

If the upload limit changes, increase the total body limit enough to include
multipart boundaries and form fields, then update the ingress limit to match.
Do not set the proxy lower than the documented product limit without documenting
that smaller operational limit. Verify both a body just below and just above
the chosen edge limit in deployment smoke tests.

## Regression coverage

`config.test_request_limits` exercises early total-body rejection, missing and
malformed lengths, exact-limit JSON, oversized streaming bodies, truncated and
malformed JSON, deeply nested JSON, parser read failures, and field-level JSON
complexity limits. `apps.lineage.tests` also checks the configured JSON limit
through the authenticated API endpoint.