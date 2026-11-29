# Execution control plane: attempts, queue state, and event history

This stage adds durable execution attempts and a user-visible queue request. It **does not dispatch jobs to an executor or run research code**.

## Queue an execution

`POST /api/v1/projects/{project_id}/executions/{execution_id}/queue/`

The endpoint:
- requires an authenticated project member with `projects.write`;
- denies auditors and read-only API keys;
- checks that the execution belongs to the project;
- verifies the stored snapshot and environment checksums still match their immutable sources;
- atomically transitions the execution from `planned` to `queued`;
- creates attempt 1, pinned to the exact snapshot and environment hashes;
- appends a queue event to the execution event history.

It returns HTTP 202 and `dispatch_status: not_dispatched`. This status is intentional: a future dispatcher/executor has not been implemented.

Repeated queue requests are rejected. The API does not create duplicate attempts.

## Attempt records

An `ExecutionAttempt` records an individual attempt, its sequence number, pinned input hashes, lifecycle state, executor identity, lease metadata, start/finish times, output manifest and a controlled error code. Identity and inputs are immutable. State changes follow a limited transition graph. Terminal attempts cannot be modified or deleted.

The lease token field is designed to store only a SHA-256 hash; raw tokens must never be persisted. Claim/lease issuance, heartbeat, validation, expiration recovery, and executor authentication are future work.

## Event records

`ExecutionEvent` is append-only and records lifecycle event type, actor type/identity and bounded metadata. Event metadata must not contain secrets, dataset values, raw logs or tokens.

## Current limitation

Queued jobs are durable database records only. There is no broker dispatch, executor claim endpoint, heartbeat, cancellation protocol, or sandbox. Do not deploy this as a code-running feature. These interfaces are the groundwork for the next engineering stage.
