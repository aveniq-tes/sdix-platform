# Execution lifecycle and recovery

This stage adds control-plane state transitions. It does **not** execute user code or download outputs.

## Executor protocol
- Claim: `POST /api/v1/executor/claim/`
- Heartbeat: `POST /api/v1/executor/attempts/{attempt_id}/heartbeat/`
- Start: `POST /api/v1/executor/attempts/{attempt_id}/start/`
- Finish: `POST /api/v1/executor/attempts/{attempt_id}/finish/` with outcome `succeeded` or `failed`
- Cancellation acknowledgement: `POST /api/v1/executor/attempts/{attempt_id}/cancel-ack/`

All executor actions require the executor bearer credential and the attempt's one-time lease token. Lease must be valid and unexpired. Finalization requires the attempt to be running.

## Researcher cancellation
`POST /api/v1/projects/{project_id}/executions/{execution_id}/cancel/` requires project write access. Queued work can be cancelled immediately. Claimed/running work enters `cancelling` and remains active until the executor acknowledges teardown or its lease expires. This avoids falsely reporting that a process has stopped.

## Result manifest
The finish endpoint accepts metadata only: artifact name, media type, byte size, SHA-256 and a relative storage key. It rejects oversized manifests, unsupported keys, invalid checksums and unsafe relative paths. No file upload or storage retrieval is enabled in this stage.

## Recovery
Run `python manage.py recover_execution_leases` periodically. Expired attempts are marked `lease_expired` and never rewritten. A new attempt is created (maximum three by default) with the same pinned snapshot and environment hashes. At the limit, the execution fails with `lease_expired_max_attempts`. Cancellation in progress becomes cancelled on lease expiry.

## Operational notes
The recovery command is not scheduled by this PR; production scheduling must be configured (for example, Celery Beat). Recovery/claim concurrency must be tested on PostgreSQL, since SQLite does not provide the row-lock behavior required for safe concurrent workers. Transport must use HTTPS and preferably mutual TLS at the executor boundary. There is no sandbox or researcher-code execution.
