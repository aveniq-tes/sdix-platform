# Executor Claim and Lease Protocol

This milestone adds authenticated executor polling and lease heartbeats. It does **not** dispatch code, provide dataset access, or execute researcher code.

## Authentication and credential provisioning

Create a machine credential from the backend:

```bash
python backend/manage.py create_executor_credential --name "executor-node-01"
```

The command displays the bearer token once. Store it in a secret manager or deployment secret, never in source control, logs, job metadata, or the database. SDIX stores only a SHA-256 digest and a lookup prefix. Revoke by setting the credential's `revoked_at` timestamp and disabling it. Revocation is permanent; issue a replacement instead.

Production must use HTTPS. The executor architecture additionally requires authenticated machine transport (prefer mTLS at the ingress/proxy); bearer credentials are application authentication, not a substitute for transport security.

## Claim

`POST /api/v1/executor/claim/`

Headers: `Authorization: Bearer <executor-token>`

Optional JSON: `{"lease_seconds": 120}`

Lease duration is limited to 30–300 seconds. The service atomically selects the oldest queued attempt (using `SELECT FOR UPDATE SKIP LOCKED` where supported), assigns it to the authenticated executor, stores only the lease-token hash, and records a claim event. A successful response returns the lease token once and the pinned snapshot/environment checksums. Empty queue returns HTTP 204.

The worker receives no dataset contents, secrets, dependency artifacts, or execution parameter values in this protocol milestone.

## Heartbeat

`POST /api/v1/executor/attempts/{attempt_id}/heartbeat/`

Headers: `Authorization: Bearer <executor-token>`

JSON: `{"lease_token": "<claim-token>", "lease_seconds": 120}`

The request must match the executor identity, attempt state, token digest, and unexpired lease. The lease is extended and a heartbeat event is recorded. The response contains the attempt state and expiry, but never the token.

## Current lifecycle and limitations

- Claim moves an attempt from queued to claimed. ResearchExecution remains queued.
- Claiming and heartbeat are transactional and append execution events.
- The database lock prevents duplicate claims on supported production databases. SQLite does not provide row-level locking and is suitable only for local tests/development.
- No start, finish, cancellation acknowledgement, lease-expiry sweeper, retry policy, sandbox, artifact intake, or code execution endpoint exists yet.
- A lease timeout does not currently recover the attempt. The recovery protocol is a later milestone.
- Executor credentials are provisioned through a management command; there is no public credential-creation endpoint.
