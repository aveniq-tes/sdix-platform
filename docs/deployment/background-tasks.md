# Background task infrastructure

SDIX uses Celery workers for long-running tasks, with Redis as the broker. Dataset inspection and malware scanning run asynchronously instead of holding an HTTP request open.

## Local Redis

Start Redis:

    docker compose up -d redis

Check connectivity:

    docker compose exec redis redis-cli ping

Expected response: `PONG`.

## Intake scan workers and Beat

Run these commands from `backend/` after installing the repository's `requirements.txt` and configuring the same production environment for every process:

    celery -A config.celery:app worker --loglevel=INFO --concurrency=1 -Q inspections
    celery -A config.celery:app worker --loglevel=INFO --concurrency=1 -Q scanning
    celery -A config.celery:app beat --loglevel=INFO

The `inspections` worker is also the operational worker for intake outbox dispatch, stale-scan recovery, upload-reservation recovery, and orphan reconciliation. Scan execution is routed only to `scanning`, which must have at least one live worker. Beat dispatches intake scans every 15 seconds, schedules stale-scan and upload-reservation recovery every 60 seconds, and runs orphan reconciliation every six hours. Run Beat once per deployment; multiple Beat instances can duplicate schedule publications.

The default root Compose profile still starts only Redis and ClamAV. To build and run the actual workers and Beat, configure `DATABASE_URL` (PostgreSQL), `DJANGO_SECRET_KEY`, and matching `SDIX_CONTAINER_UID`/`SDIX_CONTAINER_GID` values in the root `.env`, then run from the repository root:

    docker compose --profile workers up -d --build celery-operations-worker celery-scanning-worker celery-beat

The Compose services fail at startup unless `DATABASE_URL` uses PostgreSQL. They share the `./private_uploads` bind mount with a host-run API using the default storage root; if the API runs elsewhere, mount the same private storage into all processes and use matching filesystem permissions. Production object storage must likewise be the same private backend for API and scan workers. `backend/Dockerfile` supplies the Celery runtime, and `.dockerignore` excludes local secrets, database files, and private uploads from the image build context.

The scan start lease is 15 minutes and the worker execution lease is ten minutes, above the configured five-minute Celery hard task limit. The outbox distinguishes broker publication failures (up to 12 attempts), transient storage-verification failures (up to three worker attempts), never-started deliveries (up to three attempts), and worker executions (up to three attempts each). Genuine size/checksum mismatch, size-limit violation and stale metadata are terminal integrity failures and do not enter retry backoff. Exhausted events remain as dead letters. `--retry-failed` processes failed artifacts only when their existing outbox event is due and pending; it does not re-arm a `dead` event. Use the explicit re-arm procedure below after investigating a dead letter.

Expired upload reservations are recovered by the operational worker every 60 seconds. Recovery first replaces the reservation token to fence the original writer, then waits through a settling lease before inspecting storage. Verified objects are moved into quarantine and receive a scan-outbox event; missing or invalid objects are marked failed for review; transient storage failures are deferred. Recovery does not delete objects.

Orphaned intake-object reconciliation runs every six hours and is **dry-run by default**. It scans only the application-owned `organizations/` namespace and applies a 48-hour grace period (the minimum is 24 hours). Actual deletion remains disabled unless `SDIX_INTAKE_ORPHAN_CLEANUP_ENABLED=true` is explicitly configured. Set `SDIX_INTAKE_ORPHAN_GRACE_HOURS` to adjust the grace period. Review dry-run results and verify backups and storage permissions before enabling deletion. Each candidate is checked again against the database immediately before deletion.

## Re-arm a dead intake scan

Use the explicit re-arm command only after investigating and addressing the underlying dead-letter cause. Run it from `backend/`:

    python manage.py scan_quarantine --rearm-dead-event EVENT_UUID --reason "Reviewed incident and remediated cause" --ticket INC-123

`EVENT_UUID` is the UUID primary key of the dead `intake_artifactscanoutboxevent`. A non-empty plain-text `--reason` is mandatory. `--ticket` is optional and should identify the operational incident or change record when one exists.

The command derives identity from the executing operating-system account using the operating system's identity API; it does not authenticate a username supplied on the command line or in an environment variable. The OS account name must map exactly to an active Django user who is an active `owner` member of the artifact's organization. An optional `--operator USERNAME` is only an assertion that must match the derived account name; it grants no authority. If the process identity cannot be established, does not map to an active user, or lacks owner membership, the command fails closed. Denied attempts for a known tenant event are audited with no actor rather than assigning a caller-claimed identity.

Only authorized OS accounts should be able to execute the command or access the application's runtime database credentials. For unattended operations, provision a dedicated, restricted OS service account and a matching active Django identity with owner membership only for the organization it is allowed to recover. Do not use a shared root account or a caller-controlled environment variable as the executing identity.

Reasons and optional ticket references reject Unicode formatting/control characters and are limited to 120 characters. Re-arm reasons and ticket references are visible to authorized tenant users and operators through audit records; do not include secrets, file contents, or sensitive storage details.

A re-arm resets broker, delivery and worker attempt counters and clears publication/lease timestamps and the current `last_error`. It preserves the previous broker, delivery and worker counts plus the previous `last_error`, reason, ticket and executing identity in append-only audit metadata. Re-arm is appropriate only for an investigated, remediated failure on a quarantined or failed artifact. Repeated re-arm must not replace investigation of broker, storage, worker or scanner failures; a dead event should not be repeatedly reset until the root cause is resolved.

## Legacy private-storage keys

Migration `0003` changed the upload path for new artifacts but did not move existing objects. A database reference that still begins with `pending/` remains readable through the configured private storage backend; no public URL or alternate storage root is introduced. Use the staged management command before planning cleanup:

    python manage.py migrate_legacy_artifact_storage --database default
    python manage.py migrate_legacy_artifact_storage --database default --execute --batch-size 100

The first invocation is a dry run. Execution copies each object to a deterministic tenant/dataset/version/artifact key derived from database relationships, streams a size and SHA-256 verification, and only then updates the database reference. The legacy object is intentionally retained, including across interrupted and repeated runs. Review aggregate command results and database references after completion; preserve a storage/database backup and observe the applicable retention period before any separate, approved cleanup. The command never deletes legacy objects.

## Intake migration rollback safety

Migrations `0005_intake_scan_outbox_reliability` and `0006_intake_scan_outbox_backfill` are intentionally irreversible through Django's normal migration command because reversing them would destroy durable delivery attempts, leases, or backfilled operational state. Before any application rollback, pause Beat and intake workers, drain or account for queued/in-flight scan messages, and take a protected database snapshot that includes `intake_artifactscanoutboxevent` rows and artifact states; preserve broker state separately because a database snapshot does not contain queued Celery messages.

Prefer an application-code rollback while leaving the database at `0006`; do not run `migrate intake 0004` or fake the migration. Keep intake dispatch disabled while running an older application version because it does not understand lease fencing. To resume, deploy the current compatible code, leave the schema at `0006`, let the scheduled recovery reconcile expired published events, then start the `inspections` and `scanning` workers before re-enabling Beat. If an operator bypasses the reversal guard and removes the schema, no automatic restore of broker/outbox state is provided; restore the protected database snapshot and reconcile queued work under a reviewed recovery procedure before restarting workers.

## Start an inspection worker

From `backend/`, after installing `requirements.txt` at the repository root and configuring the development environment:

    celery -A config.celery:app worker --loglevel=INFO --concurrency=1 -Q inspections

The worker consumes the dedicated `inspections` queue. The inspection health-check, inspection outbox dispatcher/recovery, and intake outbox dispatcher/recovery tasks are routed to the same operational queue. Start Celery Beat separately:

    celery -A config.celery:app beat --loglevel=INFO

Both processes are required for inspection dispatch and recovery; intake additionally requires the dedicated `scanning` worker described above. Beat schedules both outboxes every 15 seconds and both recovery tasks every 60 seconds.

## Inspection lifecycle and recovery

1. The API validates organisation membership, dataset version, and scanner-clean artifact.
2. SDIX creates an `InspectionRun` and its `InspectionOutboxEvent` in one database transaction.
3. Beat dispatches due outbox events to Celery. Temporary broker errors receive exponential backoff (15 seconds to 15 minutes); after 12 attempts an event is retained as dead letter.
4. A worker claims the run, changes it to `running`, executes the inspector, and persists findings and summary.
5. Clients poll `GET /api/v1/inspection-runs/<run-id>/` for state and results.

Each inspection attempt records its start time and increments `attempt_count`. Recovery re-dispatches jobs that have remained `running` for at least 10 minutes. The worker claims a stale job under a database row lock, so duplicate recovery messages cannot start concurrent attempts. A maximum of three attempts is allowed; a job that repeatedly loses its worker is marked failed with `worker_lost_max_attempts`. The hard Celery task limit is five minutes, below the ten-minute stale threshold.

Inspection findings and the completed state are committed in one database transaction. If the worker dies during result persistence, that transaction rolls back, allowing a later attempt without duplicating findings. Worker and Beat processes must both be running for automatic recovery.

## Transactional outbox and dispatch retries

The inspection run and its `InspectionOutboxEvent` are committed together. This closes the database-to-Redis gap: even if the web process exits immediately after the database commit, the outbox event remains available for a later dispatcher cycle. Celery Beat runs `sdix.inspection.dispatch_outbox` every 15 seconds and checks up to 100 due events per pass.

Temporary broker errors are retried with exponential backoff starting at 15 seconds and capped at 15 minutes. After 12 unsuccessful attempts, an event moves to the `dead` state for operator investigation; it is not silently deleted. Successful publication records `published_at`. The inspection worker remains idempotent at the database state-transition boundary, so duplicate delivery after an uncertain broker acknowledgement does not create duplicate findings.

## Operational monitoring

Staff users can request `GET /api/v1/operations/inspections/` for an operational snapshot. The endpoint requires an authenticated staff account and intentionally returns counts and ages only—never dataset names, row data, event payloads, or user information.

The response reports:
- Worker heartbeat age for the `inspections` queue.
- Number of queued and running inspection jobs, plus the age of the oldest queued job.
- Pending outbox count and age of the oldest pending event.
- Dead-letter count and machine-readable alert codes.

The existing recovery task records a heartbeat in the shared cache each time a worker processes it. A heartbeat older than 150 seconds is considered stale. Alerts are raised when the oldest queued job exceeds five minutes, the oldest pending outbox event exceeds two minutes, or any dead-letter event exists. These are initial operational warning thresholds, not service-level guarantees.

The heartbeat uses Django's configured shared cache. Production must use the shared Redis cache; local-memory cache is only suitable for single-process development. If Beat is stopped, no new recovery task is published and the heartbeat eventually becomes stale. If the worker is stopped, queued recovery tasks cannot refresh it. A cache failure is logged but does not prevent the recovery task from re-dispatching stale inspections.

This endpoint is an internal operator view, not a public metrics feed. Connect external alerting to it only through a trusted monitoring identity or a future dedicated metrics integration.

## Worker storage requirement

The API and worker must both access the same artifact storage. In local development this means the same private upload directory. In production, use shared durable storage (for example, a private object-storage backend) rather than separate ephemeral disks.

## Premium processing architecture

The initial asynchronous implementation routes all inspections to the `inspections` queue. It intentionally does not infer paid status or grant priority.

When billing and entitlements are implemented, SDIX will select queue/capacity based on the organisation's verified plan, not a client-provided request field. Planned tiers can use separate queues and worker capacity (standard, priority, and reserved/dedicated), plus concurrency and resource quotas. Premium scheduling must improve wait time without starving standard jobs, and the plan must define measurable service targets.

## Configuration

- `CELERY_BROKER_URL`: broker URL; defaults to `REDIS_URL` or local Redis database 1.
- `CELERY_RESULT_BACKEND`: result backend URL; defaults to `REDIS_URL` or local Redis database 2.
- `SDIX_CELERY_TASK_SOFT_TIME_LIMIT`: soft task limit in seconds (default 240).
- `SDIX_CELERY_TASK_TIME_LIMIT`: hard task limit in seconds (default 300).
- Outbox retry policy: 12 attempts, exponential backoff from 15 seconds to a 15-minute cap.

Inspection results are stored in PostgreSQL, not Celery's result backend.
