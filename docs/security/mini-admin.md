# Mini Admin and Secret Django Admin Path

The mini admin is a small, server-rendered administration surface at the
independently configured `MINI_ADMIN_PATH`. It is intentionally separate from
Django Admin:

- Its authentication **never** calls `django.contrib.auth.login()`, so signing
  in to the mini admin does not create a Django Admin session.
- Django Admin continues to enforce its own staff status, model permissions,
  CSRF checks and session authentication.
- Both panels use independent, high-entropy configured paths instead of
  `/admin/` and `/mini-admin/`.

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

## Analytics & Intelligence access

The detailed Analytics & Intelligence report has a dedicated page in each
admin surface. Use the deployment's configured path segments to open it:

- Mini Admin: `https://<application-host>/<MINI_ADMIN_PATH>/analytics/`
- Django Admin: `https://<application-host>/<DJANGO_ADMIN_PATH>/analytics/`

Do not replace these placeholders with secret path values in tickets, chat,
public documentation or source control. Operators should retrieve the current
values from the deployment secret manager and share the resulting URLs only
with authorized administrators through an approved private channel.

Mini Admin analytics requires an active user in the `Mini Admin Manager`
group. Grant that access to an existing account with:

```bash
python backend/manage.py mini_admin_access <username> --manager
```

Django Admin analytics requires an active staff account that is either a
superuser or a member of `Full Django Admin Access`. The group is only an
analytics access marker: it does not set `is_staff`, make a user a superuser,
or grant other Django Admin model permissions. Grant the marker to an existing
account with:

```bash
python backend/manage.py mini_admin_access <username> --full-admin
```

To provision one existing account for both analytics pages, the command can
grant both groups together with `--manager --full-admin`. It does not create
users or change staff/superuser status; those must be managed separately using
the approved Django account-provisioning process. Use `--revoke` with the
relevant options to remove the corresponding groups.

Pushing `feat/private-object-storage` to GitHub updates the branch but does not
by itself deploy the application. Confirm that the release/deployment process
has deployed commit `abd9a17` (or a later commit containing the analytics
feature) before troubleshooting the page as missing. Deploy the application's
static assets through the normal release process when required.

## Authentication

### Username or email plus password

The login form accepts a username or a **unique** email address. Authentication
still uses Django's configured authentication backend and password hashers.
Passwords are never stored by the mini admin.

The mini admin issues its own signed, path-scoped cookie:

- name: path-derived `sdix_mini_admin_<digest>`; the legacy fixed name is
  accepted only during an explicitly configured `/mini-admin/` migration alias
- path: the configured Mini Admin path (not sent to Django Admin or API routes)
- `HttpOnly`, `SameSite=Lax`, `Secure` by default outside debug
- signed with `DJANGO_SECRET_KEY`
- bound to the user's current password hash, so a password change or reset
  invalidates every existing mini admin cookie
- revalidated against `is_active` and group membership on every request

Idle and absolute lifetimes are configurable. Login attempts are rate limited
per client IP and identifier using the configured Django cache. Production
must use Redis so limits are shared across workers.

Django Admin uses its own native session authentication. Its login is throttled
per client IP and identifier, failed and successful login events are written
without credential values to the append-only admin audit log, and authenticated
admin sessions expire after the configured idle and absolute limits.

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
2. Add the exact redirect URI using the configured Mini Admin path:
   `https://api.example.com/<MINI_ADMIN_PATH>/auth/google/callback/`.
3. Set the following environment variables (secrets only via the platform
   secret manager):

```dotenv
MINI_ADMIN_GOOGLE_ENABLED=true
GOOGLE_OAUTH_CLIENT_ID=...
GOOGLE_OAUTH_CLIENT_SECRET=...
GOOGLE_OAUTH_REDIRECT_URI=https://api.example.com/<MINI_ADMIN_PATH>/auth/google/callback/
# Optional:
MINI_ADMIN_GOOGLE_ALLOWED_DOMAINS=example.org,example.com
MINI_ADMIN_GOOGLE_TIMEOUT_SECONDS=10
MINI_ADMIN_OAUTH_STATE_SECONDS=600
```

If Google OAuth is disabled, the password form still works and the Google
button is not shown. Enabling OAuth with missing or invalid credentials fails
startup rather than silently exposing a broken flow.

## Independent secret admin paths

`DJANGO_ADMIN_PATH` and `MINI_ADMIN_PATH` independently control the path
segments for Django Admin and Mini Admin. They must be distinct. Unless an
operator explicitly configures a temporary previous-path alias, `/admin/` and
`/mini-admin/` return 404.

Generate each value independently:

```powershell
python backend\manage.py generate_admin_path
python backend\manage.py generate_mini_admin_path
```

Store the output in the hosting platform's secret manager and inject it as:

```dotenv
DJANGO_ADMIN_PATH=<generated-django-admin-path>
MINI_ADMIN_PATH=<generated-mini-admin-path>
```

Do not put generated values in source control, public documentation, API
responses, public navigation or frontend bundles. Startup validates both
values, rejects collisions and invalid path syntax without echoing the secret.
Production refuses to start if either current path is unset or invalid. In
development, unset paths derive stable, distinct values from `DJANGO_SECRET_KEY`
so restarts do not change them; this is a local-only convenience.

### Controlled path rotation

1. Generate both new path values and store them securely. Keep the currently
   active values available to authorized operators.
2. In one deployment, set each new current value and set the matching
   `DJANGO_ADMIN_PREVIOUS_PATH` / `MINI_ADMIN_PREVIOUS_PATH` to its former
   current value. For the one-time migration from the old fixed routes, the
   corresponding previous value may be `admin` or `mini-admin`.
3. Deploy all application workers with the same configuration. Verify both new
   URLs using authorized accounts before distributing them over a secure
   channel. Native admin sessions survive the path change; Mini Admin users can
   reauthenticate at the new path, and its cookie/logout handling covers both
   paths during the overlap. In-progress Google OAuth attempts may need a retry.
4. After operators confirm access at the new URLs, remove both previous values
   and redeploy. The old aliases then return 404. Keep a controlled rollback
   plan in the secret manager rather than leaving aliases enabled indefinitely.

Current admin paths are not generated into public links. `reverse()` emits only
the current path, and all routes continue to enforce normal authentication and
authorization; hiding a URL is not an access-control mechanism.

### Django Admin theme (Unfold)

Django Admin uses [Unfold](https://unfoldadmin.com/) for layout, navigation,
forms and inlines. Unfold replaces only admin templates and static assets:

- `unfold` and its optional filter/form integrations are listed before
  `django.contrib.admin` in `INSTALLED_APPS`.
- `UNFOLD` in `backend/config/settings.py` sets the SDIX title, header, symbol
  and primary color. There are no theme environment variables.
- Project admin classes subclass `unfold.admin.ModelAdmin` and inlines subclass
  `unfold.admin.TabularInline` so change forms and inlines pick up the theme.
- Authentication, staff checks, model permissions, CSRF and sessions are still
  provided by `django.contrib.admin`; Unfold does not bypass them.
- Run `collectstatic` during deployment so Unfold's admin assets are served by
  the production static file handler.

### Motion and accessibility

Both administration surfaces include a small, decorative CSS motion layer:

- Django Admin: `sdix_admin/admin-animations.css`, loaded through
  `UNFOLD["STYLES"]`. It adds page, sidebar, dashboard cards and charts,
  changelist-row, button, form-control, modal and login entrances plus
  hover/focus transitions.
- Mini admin: appended to `mini_admin/app.css`. It adds sidebar, page, panel,
  stat-card, chart, table-row, button, field, alert and sign-in card entrances
  plus hover/focus transitions.
- `sdix_admin/admin-interactions.js` adds accessible password visibility and
  submit feedback to both sign-in surfaces; it does not inspect credentials.
- Animations never change authentication, permissions, layout, focus order or
  form behavior. They are disabled with `prefers-reduced-motion: reduce`.
- Run `collectstatic` after changing either stylesheet.

## Enforced administrative TOTP MFA

Both administrative login paths require a first factor followed by a confirmed
TOTP factor or a one-time recovery code. Mini Admin password and Google OAuth
logins enter the challenge flow; Django Admin's normal login route is replaced
by the same MFA-gated flow. A user without a confirmed factor is directed to
enrollment and receives no Mini Admin cookie or Django Admin session until
enrollment is confirmed. `AdminMFADevice` stores one factor per user. TOTP
seeds are encrypted with AES-256-GCM and user-bound associated data; recovery
codes are displayed once and persisted only as SHA-256 digests. A TOTP timestep
cannot be reused, and each recovery code can be consumed once. The authenticated
session/cookie is bound to the factor credential version so resets invalidate
existing admin access.

### Encryption key provisioning and recovery

- Set `MINI_ADMIN_MFA_ENCRYPTION_KEY` in the deployment secret manager to a
  URL-safe base64 encoding of exactly 32 cryptographically random bytes. It is
  separate from `DJANGO_SECRET_KEY`; do not store it in source control, a
  container image, application logs, or a database.
- Keep the key stable across restarts and back it up under the same access
  controls as the encrypted database backups. Losing the key makes existing
  TOTP seeds undecryptable; the factors must then be reset and re-enrolled.
- The current implementation has a single active encryption key and no
  transparent key-ring rotation. Do not replace the configured value while
  factors are enrolled. Plan a controlled reset/re-enrollment maintenance
  window and retain the old key until all existing factors are reset. The
  audited operator reset flow advances the credential version and invalidates
  sessions; administrators must enroll and confirm a replacement factor.
- Configure the shared cache for all web instances. MFA attempts are counted
  by account and client IP; the default is five failures in a 15-minute
  window, and a successful second factor clears those counters.

### Enrollment, recovery, and reset

- Users enroll from an authenticated admin security flow; the setup secret and
  `otpauth://` URI are returned only for the pending setup display. A valid
  confirmation is required before the factor becomes active.
- After confirmation, display the generated recovery codes once and direct the
  administrator to store them in an approved password manager. The platform
  cannot display them again. A consumed code must never be accepted again.
- A lost authenticator is handled by an authorized manager or superuser using
  an audited reset with one approved reason code: `lost_device`,
  `suspected_compromise`, `user_request`, or `other`. Free-text reasons are not
  accepted or written to audit metadata. Reset disables the factor, deletes
  its recovery digests, and advances the credential version. The user must
  enroll and confirm a new factor before normal MFA-protected sign-in.
- Never send TOTP values, recovery codes, provisioning URIs, seeds, or cookies
  to support tickets or audit metadata. Audit events record only the actor,
  outcome, reason code, and target account.

## Security controls

- CSRF protection on every state-changing form via Django middleware.
- Append-only mini admin audit log for sign-in, OAuth failures, logout,
  activation/deactivation, access changes, password changes, native Django
  Admin sign-in, MFA enrollment/verification/recovery/reset, and admin login
  failures.
- Audit metadata is allow-listed; tokens, codes, cookies and raw OAuth responses
  are never persisted.
- Safe `next` redirects restricted to same-host mini admin paths.
- No secrets in templates, static assets, client-side code or logs.
- Session cookie path isolation plus a separate signed cookie format.
- Django Admin login throttling is backed by the configured shared cache, with
  a 30-minute idle timeout and 8-hour absolute session limit by default.
- HTTPS redirect and secure cookies are enabled by the existing production
  settings; proxy headers must only be trusted from a configured proxy.
- Minimum-length, complexity and common-password validation reuse Django's
  configured password validators.

## Configuration reference

| Variable | Default | Notes |
| --- | --- | --- |
| `DJANGO_ADMIN_PATH` / `MINI_ADMIN_PATH` | distinct dev-derived paths | Both required in production; generate separately. |
| `DJANGO_ADMIN_PREVIOUS_PATH` / `MINI_ADMIN_PREVIOUS_PATH` | empty | Temporary aliases for staged rotation; remove after cutover. |
| `DJANGO_ADMIN_SESSION_IDLE_SECONDS` | `1800` | Native admin inactivity timeout. |
| `DJANGO_ADMIN_SESSION_ABSOLUTE_SECONDS` | `28800` | Native admin absolute session lifetime. |
| `DJANGO_ADMIN_LOGIN_MAX_ATTEMPTS` | `5` | Failed native admin attempts before throttling. |
| `DJANGO_ADMIN_LOGIN_LOCKOUT_SECONDS` | `900` | Native admin throttle window. |
| `MINI_ADMIN_SESSION_IDLE_SECONDS` | `1800` | Sliding idle timeout. |
| `MINI_ADMIN_SESSION_ABSOLUTE_SECONDS` | `28800` | Maximum session age. |
| `MINI_ADMIN_LOGIN_MAX_ATTEMPTS` | `5` | Failed attempts before lockout. |
| `MINI_ADMIN_LOGIN_LOCKOUT_SECONDS` | `900` | Lockout window. |
| `MINI_ADMIN_MFA_ENCRYPTION_KEY` | empty | Required outside debug mode; URL-safe base64 for 32 random bytes, stored only in a secret manager. |
| `MINI_ADMIN_MFA_CHALLENGE_SECONDS` | `300` | Lifetime of a non-authorizing pre-authentication challenge. |
| `MINI_ADMIN_MFA_MAX_ATTEMPTS` | `5` | Failed MFA attempts per account/IP before lockout. |
| `MINI_ADMIN_MFA_LOCKOUT_SECONDS` | `900` | MFA lockout window. |
| `MINI_ADMIN_MFA_RECOVERY_CODE_COUNT` | `10` | One-time recovery codes issued after enrollment confirmation; maximum `20`. |
| `MINI_ADMIN_COOKIE_SECURE` | `true` outside debug | Force `Secure` cookie flag. |
| `MINI_ADMIN_GOOGLE_ENABLED` | auto | Enabled automatically when both credentials are set. |
| `GOOGLE_OAUTH_CLIENT_ID` / `GOOGLE_OAUTH_CLIENT_SECRET` | empty | Must be set together. |
| `GOOGLE_OAUTH_REDIRECT_URI` | empty | Exact HTTPS callback using the configured Mini Admin path. |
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
- Shared TOTP persistence and verification are implemented, but the password,
  Google OAuth, and Django Admin login gates are not yet wired. Do not treat
  local MFA as enforced or expose the panels for production use until those
  gates, session invalidation, and operator reset workflow pass their final
  regression suite. Google OAuth alone is not proof of MFA.
- Production rate limits require a shared cache such as Redis; the development
  local-memory cache is per process.
