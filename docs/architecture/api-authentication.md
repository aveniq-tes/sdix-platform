# SDIX API Authentication and Key Scopes v0.1

## Authentication methods
The development API supports Django session authentication and HTTP Basic authentication. Scoped SDIX API keys are the developer integration credential. Production identity federation/OIDC remains future work. HTTP Basic authentication is enabled only in development; production uses sessions and SDIX API keys.

## API key lifecycle
- Issued by an active organisation owner/admin for their own user account.
- Token is generated once and returned only during creation.
- Only the SHA-256 digest of the secret is stored.
- Token format: sdix_api_<key UUID>.<secret>.
- Scopes are fixed at issuance; changing permissions requires revoking and replacing the key.
- Keys can expire and are permanently revocable.
- Active organisation membership is checked at authentication time.
- Key metadata can be listed; the secret is never returned again.

## Scope vocabulary
organizations.read, datasets.read, datasets.write, uploads.create, claims.read, claims.write, evidence.write, reviews.write, audit.read, grants.read, grants.manage, policy.check.

## Enforcement
API key scopes are checked in addition to authentication, tenant membership, role checks, and Rights & Policy decisions. A key with datasets.read cannot write datasets. Views without an explicit required scope deny API-key access by default. Key-management endpoints cannot be accessed using API keys.

## Security limits
API keys are bearer credentials. Store them in secret managers/environment variables, never in source code or logs. HTTPS is required in deployment. Rotation/revocation and expiry are supported. Rate limits, IP restrictions, device-bound credentials, OIDC, and key usage analytics remain future work.
