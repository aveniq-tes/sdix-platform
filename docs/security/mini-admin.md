# Mini Admin and Secret Django Admin Path

The mini admin is a small, server-rendered administration surface at
`/mini-admin/`. It is intentionally separate from Django Admin:

- Its authentication **never** calls `django.contrib.auth.login()`, so signing
  in to the mini admin does not create a Django Admin session.
- Django Admin continues to enforce its own staff status, model permissions,
  CSRF checks and session authentication.
- Django Admin is mounted at a configurable, non-default prefix instead of
  `/admin/`.

The custom admin prefix is **obscurity, not authentication**. It reduces noise
from automated scanners but does not replace Django's authorization checks.

## Access model

Three groups are created by a data migration:

| Group | Purpose |
| --- | --- |
| `Mini Admin Access` | Read access to the overview, users, organizations, activity and settings pages. |
| `Mini Admin Manager` | Everything in `Mini Admin Access`, plus activating/deactivating eligible users and granting/revoking `Mini Admin Access`. |
| `Full Django Admin Access` | Informational marker used by deployers. It grants nothing by itself; real Django Admin access still requires `is_staff` and model permissions. |

Rules enforced by the server:

- Mini admin access always requires explicit group membership. Superuser and
  staff flags are **not** enough.
- Google sign-in never creates users, never grants groups, and never sets
  `is_staff` or `is_superuser`.
- Managers cannot modify themselves, staff users, superusers, or other
  managers.
- Managers cannot change passwords, staff flags, superuser flags, or Django
  permissions from the mini admin.
- Users and organizations are read-only except for the manager actions above.

### Bootstrap the first mini admin user

Create or choose an existing Django user, then grant group membership
explicitly:

```bash
python backend/manage.py mini_admin_access <username>
python backend/manage.py mini_admin_access <username> --manager
```

To revoke:

```bash
python backend/manage.py mini_admin_access <username> --revoke
```

The command never creates users. Add `--full-admin` to also add the
informational `Full Django Admin Access` group.

## Authentication

### Username or email plus password

The login form accepts a username or a **unique** email address. Authentication
still uses Django's configured authentication backend and password hashers.
Passwords are never stored by the mini admin.

The mini admin issues its own signed cookie:

- name: `sdix_mini_admin`
- path: `/mini-admin/` (not sent to Django Admin or API routes)
- `HttpOnly`, `SameSite=Lax`, `Secure` by default outside debug
- signed with `DJANGO_SECRET_KEY`
- bound to the user's current password hash, so a password change or reset
  invalidates every existing mini admin cookie
- revalidated against `is_active` and group membership on every request

Idle and absolute lifetimes are configurable. Login attempts are rate limited
per client IP and identifier using the configured Django cache. Production
should use Redis so limits are shared across workers.

### Google OAuth

The Google integration uses the authorization-code flow with PKCE and validates:

- signed, short-lived `state` cookie
- PKCE `code_verifier` / `S256` challenge
- ID token signature and claims via Google's tokeninfo endpoint
- issuer, audience, authorized party, expiry and issue time
- `nonce`
- verified email address
- optional email-domain allow list
- an existing, active, pre-authorized Django user

The Google subject (`sub`) is bound to the existing user in
`MiniAdminIdentity`. If the user changes their Google email but presents the
same subject, the stored email is updated. A subject or email that maps to a
different account is rejected and must be resolved by an administrator.

#### Google Cloud setup

1. Create an OAuth 2.0 Client ID of type **Web application**.
2. Add the exact redirect URI, for example
   `https://api.example.com/mini-admin/auth/google/callback/`.
3. Set the following environment variables (secrets only via the platform
   secret manager):

```dotenv
MINI_ADMIN_GOOGLE_ENABLED=true
GOOGLE_OAUTH_CLIENT_ID=...
GOOGLE_OAUTH_CLIENT_SECRET=...
GOOGLE_OAUTH_REDIRECT_URI=https://api.example.com/mini-admin/auth/google/callback/
# Optional:
MINI_ADMIN_GOOGLE_ALLOWED_DOMAINS=example.org,example.com
MINI_ADMIN_GOOGLE_TIMEOUT_SECONDS=10
MINI_ADMIN_OAUTH_STATE_SECONDS=600
```

If Google OAuth is disabled, the password form still works and the Google
button is not shown. Enabling OAuth with missing or invalid credentials fails
startup rather than silently exposing a broken flow.

## Secret Django Admin path

`DJANGO_ADMIN_PATH` controls the path segment where Django Admin is mounted.
`/admin/` then returns 404.

Generate a value:

```bash
python backend/manage.py generate_admin_path
```

Set it in the environment and restart the application:

```dotenv
DJANGO_ADMIN_PATH=sdix-<random-value>
```

Validation rules:

- one URL path segment, 16-128 characters
- letters, digits, dot, underscore, tilde and hyphen only
- no query string, fragment, path separator or `..`
- cannot collide with reserved routes such as `admin`, `api`, `health` or
  `mini-admin`

Outside development, the application refuses to start when the value is
missing or invalid. In development, an unset value derives a stable path from
`DJANGO_SECRET_KEY` so restarts do not change the URL. Treat that derived path
as local-only convenience.

Rotating the path means changing `DJANGO_ADMIN_PATH` and restarting. Bookmark
the new URL; old bookmarks return 404. Django Admin authentication and
permissions are unchanged.

## Security controls

- CSRF protection on every state-changing form via Django middleware.
- Append-only mini admin audit log for sign-in, OAuth failures, logout,
  activation/deactivation, access changes and password changes.
- Audit metadata is allow-listed; tokens, codes, cookies and raw OAuth responses
  are never persisted.
- Safe `next` redirects restricted to same-host mini admin paths.
- No secrets in templates, static assets, client-side code or logs.
- Session cookie path isolation plus a separate signed cookie format.
- Minimum-length, complexity and common-password validation reuse Django's
  configured password validators.

## Configuration reference

| Variable | Default | Notes |
| --- | --- | --- |
| `DJANGO_ADMIN_PATH` | dev-derived | Required outside debug. |
| `MINI_ADMIN_SESSION_IDLE_SECONDS` | `1800` | Sliding idle timeout. |
| `MINI_ADMIN_SESSION_ABSOLUTE_SECONDS` | `28800` | Maximum session age. |
| `MINI_ADMIN_LOGIN_MAX_ATTEMPTS` | `5` | Failed attempts before lockout. |
| `MINI_ADMIN_LOGIN_LOCKOUT_SECONDS` | `900` | Lockout window. |
| `MINI_ADMIN_COOKIE_SECURE` | `true` outside debug | Force `Secure` cookie flag. |
| `MINI_ADMIN_GOOGLE_ENABLED` | auto | Enabled automatically when both credentials are set. |
| `GOOGLE_OAUTH_CLIENT_ID` / `GOOGLE_OAUTH_CLIENT_SECRET` | empty | Must be set together. |
| `GOOGLE_OAUTH_REDIRECT_URI` | empty | Must end at `/mini-admin/auth/google/callback/`. |
| `MINI_ADMIN_GOOGLE_ALLOWED_DOMAINS` | empty | Optional comma-separated allow list. |
| `MINI_ADMIN_GOOGLE_TIMEOUT_SECONDS` | `10` | HTTP timeout for Google calls. |
| `MINI_ADMIN_OAUTH_STATE_SECONDS` | `600` | OAuth state cookie lifetime. |

## Limitations

- The mini admin shows platform-wide read-only data. It does not implement a
  per-organization tenant boundary for administrators; group membership is the
  authorization boundary.
- Managers can grant/revoke mini admin read access and activate/deactivate
  eligible users only. Broader user administration remains in Django Admin.
- Google sign-in requires an existing user with a matching verified email (or an
  already-linked Google subject). There is no self-service registration.
- The secret admin path is not a substitute for strong authentication. Protect
  Django Admin with staff-only accounts, least-privilege permissions, HTTPS and
  network controls.
- Production rate limits require a shared cache such as Redis; the development
  local-memory cache is per process.
