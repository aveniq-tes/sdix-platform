# Background task infrastructure

SDIX uses Celery workers for long-running tasks, with Redis as the broker. Dataset inspection runs asynchronously instead of holding an HTTP request open.

## Local Redis

Start Redis:

    docker compose up -d redis

Check connectivity:

    docker compose exec redis redis-cli ping

Expected response: `PONG`.

## Start an inspection worker

From the repository root, after installing `requirements.txt` and configuring the development environment:

    celery -A config.celery:app worker --loglevel=INFO --concurrency=1 -Q inspections

The worker consumes the dedicated `inspections` queue. The health-check, outbox dispatcher, and recovery tasks are routed to the same queue. Start Celery Beat separately:

    celery -A config.celery:app beat --loglevel=INFO

Both processes are required. Beat schedules outbox dispatch every 15 seconds and stale-job recovery every 60 seconds.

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
