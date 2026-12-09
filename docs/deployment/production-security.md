# Production deployment security checklist

SDIX is not production-ready solely because Django starts. Production must use managed secrets, PostgreSQL, shared cache, private persistent storage, and an explicitly configured HTTPS termination path.

## Required environment

- `DJANGO_DEBUG=false`
- A generated, high-entropy `DJANGO_SECRET_KEY` stored in the provider's secret manager; never reuse development secrets.
- Independently generated `DJANGO_ADMIN_PATH` and `MINI_ADMIN_PATH` values stored in the secret manager; path concealment is never a substitute for authorization.
- Explicit `DJANGO_ALLOWED_HOSTS` (hostnames only, no wildcard).
- `DJANGO_CSRF_TRUSTED_ORIGINS` with full HTTPS origins for any trusted browser frontends.
- `DATABASE_URL` for PostgreSQL with provider-supported TLS.
- Separate database login credentials for runtime and migration jobs; follow `docs/deployment/database-roles.sql`.
- `MINI_ADMIN_MFA_ENCRYPTION_KEY` in the secret manager; admin MFA enrollment and confirmed-factor login are mandatory on both admin surfaces.
- `REDIS_URL` for shared throttling/cache state.
- A private, persistent `SDIX_PRIVATE_UPLOAD_ROOT`; do not mount it under public static/media paths.
- Private ClamAV connectivity. Do not expose the scanner port publicly.

Template: `.env.production.example`. It is a template only and must never contain actual credentials.

## HTTPS and reverse proxy

`SDIX_SECURE_SSL_REDIRECT=true` redirects HTTP to HTTPS. When HTTPS is terminated at a trusted reverse proxy, set `SDIX_TRUST_PROXY_SSL_HEADER=true` only if that proxy reliably sets and overwrites `X-Forwarded-Proto`. Do not trust this header from arbitrary clients.

Verify the provider's proxy behavior before enabling redirect/header settings. A misconfigured proxy can cause redirect loops or falsely identify requests as secure.

## Cookies and browser security

Outside DEBUG, session and CSRF cookies are marked Secure; session cookies are HttpOnly; SameSite is Lax. HSTS defaults to one year in production. Do not enable HSTS subdomains or preload until every relevant subdomain is HTTPS-ready and the domain owner intentionally accepts the long-lived policy.

## Database identity separation

Web and worker processes use the `sdix_runtime` role; the deployment migration
job uses `sdix_migrator`. Inject each role's connection string only into the
process that needs it. In this deployment, `DATABASE_URL` is per-process: the
migration job receives the migrator URL while web/worker services receive the
runtime URL. Do not make the runtime role an owner of application tables or a
member of the migration role.

The runtime role can perform normal application DML but cannot update/delete
append-only audit or policy history, nor truncate tables. PostgreSQL triggers
also reject direct row updates/deletes on those histories and enforce
transformation approval/source-version binding. Migration credentials remain
privileged and must be separately stored and absent from web/worker
environments. Review object ownership and role membership during deployment;
existing tables must be owned by the migration role for future schema changes.

## Migration and rollback verification

Before a production deployment, apply migrations to a recent restored backup in
a staging PostgreSQL instance, run the database-backed security suite, and test
the documented reverse migration on a disposable clone. Do not run reverse
migrations against production data as a rollback strategy; deploy a forward
fix or restore from a verified backup. Keep a database snapshot and recovery
point objective/retention policy before production migrations.

## Administrative access and URL rotation

Both admin paths must be configured independently on every application worker.
Use the management commands documented in `docs/security/mini-admin.md` to
generate them, and deliver current URLs only to authorized operators through a
secure channel. Never add them to public navigation, API output, source control
or frontend bundles.

For rotation, deploy the new current path alongside the old value in its
matching `*_PREVIOUS_PATH` setting. Verify authorized access at the new URL,
distribute it securely, then remove the previous alias and redeploy. The aliases
are intentionally temporary; do not keep the old predictable `/admin/` or
`/mini-admin/` routes enabled after the migration window.

Django Admin login attempts use shared-cache throttling and its sessions have
idle and absolute expiry. Both panels continue to rely on their configured
authentication and permission systems. MFA is not enforced by this application;
enforce it at the identity provider or implement a supported MFA integration
before production exposure.

## Host/origin configuration

- `ALLOWED_HOSTS` must list actual API hostnames.
- CSRF trusted origins must include scheme, e.g. `https://console.example.com`.
- Do not add wildcard origins to solve browser errors.
- For cross-origin browser applications, configure CORS deliberately; SDIX currently does not enable permissive CORS middleware.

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

- The current `/health/` endpoint is a liveness response only; it does not prove database, Redis, storage, or scanner health.
- Inspection runs execute synchronously; queue-based execution is required before scaling workloads.
- The private storage backend currently relies on deployment configuration. Verify persistence, encryption at rest, access control, and disaster recovery for the chosen storage provider.
- Automated production deploy, secret rotation, backups, monitoring, and restore drills are not yet defined in-repository.
