# Executor Claim, Lease, and Lifecycle Protocol

This milestone adds authenticated executor polling, lease heartbeats, lifecycle transitions, cancellation acknowledgement, and lease-expiry recovery. It does **not** dispatch or execute researcher code, provide dataset access, or transfer artifact bytes.

## Authentication and credential provisioning

Create a machine credential from the backend:

```bash
python backend/manage.py create_executor_credential --name "executor-node-01"
```

The command displays the bearer token once. Store it in a secret manager or deployment secret, never in source control, logs, job metadata, or the database. SDIX stores only a SHA-256 digest and a lookup prefix. Revocation is permanent; issue a replacement instead.

Production must use HTTPS. Use authenticated machine transport, preferably mTLS at the ingress/proxy. Bearer credentials are application authentication, not a substitute for transport security.

## Claim and heartbeat

- Claim: `POST /api/v1/executor/claim/`
- Heartbeat: `POST /api/v1/executor/attempts/{attempt_id}/heartbeat/`

Both require `Authorization: Bearer <executor-token>`. Claim accepts an optional `lease_seconds` value from 30 to 300 seconds. It selects the oldest queued attempt using row locking and `SKIP LOCKED` where supported, assigns it to the authenticated executor, stores only the lease-token hash, and records a claim event. A successful response returns the one-time lease token and pinned snapshot/environment checksums. An empty queue returns HTTP 204.

Heartbeat requires the matching executor identity, lease-token digest, eligible attempt state, and unexpired lease. It extends the lease and records an event. The response never returns the lease token.

The executor receives no dataset contents, secrets, dependency artifacts, or researcher parameter values from these endpoints.

## Lifecycle

- Start: `POST /api/v1/executor/attempts/{attempt_id}/start/`
- Finish: `POST /api/v1/executor/attempts/{attempt_id}/finish/`
- Cancellation acknowledgement: `POST /api/v1/executor/attempts/{attempt_id}/cancel-ack/`
- Researcher cancellation: `POST /api/v1/projects/{project_id}/executions/{execution_id}/cancel/`

Executor lifecycle actions require both the executor bearer credential and the attempt's valid, unexpired lease token. Finish accepts a success or failure outcome. Success accepts a bounded metadata-only output manifest (names, media types, sizes, SHA-256 checksums, and relative storage keys); it does not upload or retrieve files.

Researcher cancellation immediately cancels queued work. Claimed or running work enters `cancelling` and is not marked cancelled until the executor acknowledges teardown or the lease expires. This avoids reporting a process stopped when SDIX has not received confirmation.

## Lease recovery

Run `python backend/manage.py recover_execution_leases` periodically. The command processes expired claims/runs in bounded batches, retains the expired attempt as history, and creates a new queued attempt using the same pinned snapshot and environment checksums. Retries are bounded (three by default). At the limit, the execution fails with `lease_expired_max_attempts`. If cancellation was pending, expiry closes the execution as cancelled.

The command is not scheduled by this milestone. Configure a production scheduler (for example, Celery Beat) before relying on automatic recovery.

## Security and production limitations

- The API is a control plane only. There is no sandbox invocation, arbitrary code execution, dataset mounting, artifact intake, artifact preview, or artifact publication.
- Output manifests are metadata, not proof that corresponding files exist or passed quarantine and review.
- SQLite does not provide the row-level locking semantics required for safe concurrent claims. Validate claim/recovery concurrency against PostgreSQL before production.
- Enforce HTTPS and preferably mTLS at the executor ingress.
- Executor credential provisioning is a management command; there is no public credential-creation endpoint.
