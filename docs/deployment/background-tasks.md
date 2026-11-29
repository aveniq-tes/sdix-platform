# Background task infrastructure

SDIX uses Celery workers for long-running tasks, with Redis as the broker. Dataset inspection now runs asynchronously instead of holding an HTTP request open.

## Local Redis

Start the Redis service:

    docker compose up -d redis

Check connectivity:

    docker compose exec redis redis-cli ping

Expected response: `PONG`.

## Start an inspection worker

From the repository root, after installing `requirements.txt` and configuring the development environment:

    celery -A config.celery:app worker --loglevel=INFO --concurrency=1 -Q inspections

The worker consumes the dedicated `inspections` queue. The health-check and recovery tasks are routed to the same queue. Start Celery Beat in a separate process so scheduled recovery runs:

    celery -A config.celery:app beat --loglevel=INFO

## Inspection lifecycle

1. The API validates organization membership, dataset version, and scanner-clean artifact.
2. SDIX persists an `InspectionRun` with state `queued`.
3. After the record is committed, the API dispatches its UUID to Celery.
4. The API responds with the queued run; it does not inspect the file inside the request.
5. A worker claims the run, changes it to `running`, executes the inspector, and persists findings and summary.
6. Clients poll the existing `GET /api/v1/inspection-runs/<run-id>/` endpoint for state and results.

## Worker crash recovery

Each inspection attempt records its start time and increments `attempt_count`. Celery Beat runs `sdix.inspection.recover_stale` every 60 seconds. It re-dispatches jobs that have remained `running` for at least 10 minutes. The worker claims a stale job under a database row lock, so duplicate recovery messages cannot start concurrent attempts. A maximum of three attempts is allowed; a job that repeatedly loses its worker is marked failed with `worker_lost_max_attempts`. The hard Celery task limit is five minutes, below the ten-minute stale threshold.

Inspection findings and the completed state are committed in one database transaction. If the worker dies during result persistence, that transaction rolls back, allowing a later attempt without duplicating findings. Worker and Beat processes must both be running for automatic recovery.

If dispatch fails, SDIX records the run as `failed` with `worker_dispatch_failed` and returns HTTP 503 with the persisted run details.

## Worker storage requirement

The API and worker must both be able to access the same artifact storage. In local development this means the same private upload directory. In production, use shared durable storage (for example, a private object-storage backend) rather than separate ephemeral disks.

## Premium processing architecture

The initial asynchronous implementation routes all inspections to the `inspections` queue. It intentionally does not infer paid status or grant priority.

When billing and entitlements are implemented, SDIX will select queue/capacity based on the organization's verified plan, not a client-provided request field. Planned tiers can use separate queues and worker capacity (standard, priority, and reserved/dedicated), plus concurrency and resource quotas. Premium scheduling must improve wait time without starving standard jobs, and the plan must define measurable service targets.

## Configuration

- `CELERY_BROKER_URL`: broker connection URL. Defaults to `REDIS_URL`, or local Redis database 1.
- `CELERY_RESULT_BACKEND`: backend URL. Defaults to `REDIS_URL`, or local Redis database 2.
- `SDIX_CELERY_TASK_SOFT_TIME_LIMIT`: soft task limit in seconds (default 240).
- `SDIX_CELERY_TASK_TIME_LIMIT`: hard task limit in seconds (default 300).

Inspection results are stored in PostgreSQL, not Celery's result backend.
