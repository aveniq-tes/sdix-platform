# Production deployment security checklist

SDIX is not production-ready solely because Django starts. Production must use managed secrets, PostgreSQL, shared cache, private persistent storage, and an explicitly configured HTTPS termination path.

## Required environment

- `SDIX_ENVIRONMENT=production` (explicit production mode; startup refuses SQLite, missing PostgreSQL URL, or missing Redis).\n- `DJANGO_DEBUG=false`
- A generated, high-entropy `DJANGO_SECRET_KEY` stored in the provider's secret manager; never reuse development secrets.
- Explicit `DJANGO_ALLOWED_HOSTS` (hostnames only, no wildcard).
- `DJANGO_CSRF_TRUSTED_ORIGINS` with full HTTPS origins for any trusted browser frontends.
- `DATABASE_URL` for PostgreSQL with provider-supported TLS.
- `REDIS_URL` for shared throttling/cache state.
- A private, persistent `SDIX_PRIVATE_UPLOAD_ROOT`; do not mount it under public static/media paths.
- Private ClamAV connectivity. Do not expose the scanner port publicly.

Template: `.env.production.example`. It is a template only and must never contain actual credentials.

## HTTPS and reverse proxy

`SDIX_SECURE_SSL_REDIRECT=true` redirects HTTP to HTTPS. When HTTPS is terminated at a trusted reverse proxy, set `SDIX_TRUST_PROXY_SSL_HEADER=true` only if that proxy reliably sets and overwrites `X-Forwarded-Proto`. Do not trust this header from arbitrary clients.

Verify the provider's proxy behavior before enabling redirect/header settings. A misconfigured proxy can cause redirect loops or falsely identify requests as secure.

## Cookies and browser security

Outside DEBUG, session and CSRF cookies are marked Secure; session cookies are HttpOnly; SameSite is Lax. HSTS defaults to one year in production. Do not enable HSTS subdomains or preload until every relevant subdomain is HTTPS-ready and the domain owner intentionally accepts the long-lived policy.

## Host/origin configuration

- `ALLOWED_HOSTS` must list actual API hostnames.
- CSRF trusted origins must include scheme, e.g. `https://console.example.com`.
- Do not add wildcard origins to solve browser errors.
- For cross-origin browser applications, configure CORS deliberately; SDIX currently does not enable permissive CORS middleware.

## Guards enforced by the application

These are checked in code and covered by `backend/config/security_tests.py`; they are not left to operator discipline.

- **Startup refusals.** With `SDIX_ENVIRONMENT=production` the app will not start if `DJANGO_DEBUG=true`, `DATABASE_URL` is missing or not PostgreSQL, or `REDIS_URL` is missing/invalid. With `DJANGO_DEBUG=false` it also will not start if `DJANGO_SECRET_KEY` is a placeholder (for example anything copied from the example files) or shorter than 32 characters, or if `DJANGO_ALLOWED_HOSTS` is empty or contains `*`.
- **Fail-closed API.** The default DRF permission is `IsAuthenticated` (not read-only for anonymous callers), so a new view that forgets to declare permissions is private rather than public.
- **Request size limits.** `RequestBodyLimitMiddleware` rejects oversized bodies with HTTP 413 before they are parsed: `SDIX_MAX_REQUEST_BODY_BYTES` for JSON (default 2 MiB) and `SDIX_MAX_UPLOAD_BYTES` plus 1 MiB of multipart overhead for uploads. It requires a declared `Content-Length` (requests without one receive HTTP 411) and reads that value, so the reverse proxy must also cap body size before forwarding; chunked requests must be bounded at the proxy/ingress. For example, configure nginx `client_max_body_size`.
- **Bounded structured input.** Client-supplied JSON metadata is limited in size and nesting depth (`apps/common/validators.py`), and free-text fields have maximum lengths. Pathologically nested JSON returns HTTP 400.
- **Errors are client errors.** Model-level `ValidationError`s and malformed identifiers (such as a non-UUID API key id or `version_id` filter) return 4xx instead of an unhandled 500.
- **Response headers.** `/api/` and `/health/` responses carry `Cache-Control: no-store`, a restrictive `Content-Security-Policy`, `Permissions-Policy` and `Cross-Origin-Resource-Policy: same-origin`, in addition to Django's `nosniff`, referrer and frame protections. The Django admin is excluded so its pages and assets keep working.
- **Database TLS.** Production database connections require TLS; the production-mode guard prevents SQLite fallback. Development database TLS can be opted in/out using `SDIX_DATABASE_SSL_REQUIRE`.
- **Sessions and passwords.** Sessions expire after 12 hours (`SDIX_SESSION_COOKIE_AGE`) and passwords must be at least 12 characters.
- **Health probes.** `/health/` is exempt from the HTTPS redirect so plain-HTTP orchestrator probes keep working; it exposes no secrets.
- **API-key hygiene.** Malformed keys return 401, and `last_used_at` is refreshed at most once a minute per key so reads do not turn into database writes. Cross-tenant operations metrics are staff-session only; API keys are refused.
- **Logging.** Logs go to stdout at `SDIX_LOG_LEVEL` (default INFO). Request bodies, credentials and dataset contents are never logged.

CI (`.github/workflows/django-ci.yml`) runs the Django deploy check against a production-like configuration, migration drift detection, the full test discovery, and `pip-audit` on the pinned dependencies, including a weekly scheduled run so new advisories surface without a push.

## Deployment process

1. Provision PostgreSQL, Redis, private durable storage, and a private scanner service.
2. Add secrets and environment variables in the hosting platform, not in Git.
3. Install dependencies and run Django deployment checks: `python backend/manage.py check --deploy`.
4. Run migrations as a controlled release step: `python backend/manage.py migrate`.
5. Start the web server using a production WSGI server (e.g. Gunicorn), not Django's development server.
6. Ensure scanner workers are running and monitor their health. Clean uploaded files must not be made public.
7. Verify `/health/`, HTTPS redirect, certificate, allowed host behavior, and upload/scanning lifecycle.
8. Back up PostgreSQL and private artifacts; test restoration, not only backup creation.
9. Monitor application errors, scanner failures, worker failures, database capacity, Redis, and storage capacity.
10. Rotate any secret suspected to have leaked; revoke exposed API keys.

## Deployment verification

From a production-like environment, run:

```sh
python backend/manage.py check --deploy
python backend/manage.py makemigrations --check --dry-run
python backend/manage.py test
```

Django's deployment check output must be reviewed and resolved. Do not silence warnings without documenting why the control is intentionally handled by the hosting layer.

## Known gaps / follow-up

- **Policy checks by non-members.** `POST /api/v1/datasets/{id}/policy-checks/` currently lets any authenticated user ask about any dataset id: an unrelated caller receives a denial and a `PolicyDecision` plus audit event are written to the owning organisation. This is covered by an existing test (`test_sensitive_action_default_denied`) and may be intentional, since the dataset id is an unguessable UUID; if it is not, return 404 unless the caller is a member or is named by a grant on the dataset.
- **Member emails.** The organisation membership list returns every member's email to any active member and to API keys with `organizations.read`. Consider restricting emails to owners and admins.
- **Role checks run after validation.** Grant creation checks the admin role in `perform_create`, after serializer validation, so an auditor can probe whether referenced ids exist through differing validation errors. Move the role check ahead of validation.
- **Worker API.** When an executor claim/complete API is added it will need lease and ownership checks; none exist yet.

- The current `/health/` endpoint is a liveness response only; it does not prove database, Redis, storage, or scanner health.
- Inspection runs execute synchronously; queue-based execution is required before scaling workloads.
- The private storage backend currently relies on deployment configuration. Verify persistence, encryption at rest, access control, and disaster recovery for the chosen storage provider.
- Automated production deploy, secret rotation, backups, monitoring, and restore drills are not yet defined in-repository.
