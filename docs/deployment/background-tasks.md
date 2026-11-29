# Background task infrastructure

SDIX uses Celery workers for long-running tasks. This foundation PR configures the task application and Redis broker but does not yet move inspection requests into the queue.

## Local Redis

Start the Redis service:

    docker compose up -d redis

Check connectivity:

    docker compose exec redis redis-cli ping

Expected response: `PONG`.

## Start a worker

From the repository root, after installing `requirements.txt` and configuring the development environment:

    celery -A config.celery:app worker --loglevel=INFO --concurrency=1

The worker runs independently of Django's HTTP server. The health-check task can be used to verify task registration; inspection is integrated in a later change.

## Configuration

- `CELERY_BROKER_URL`: broker connection URL. Defaults to `REDIS_URL`, or local Redis database 1.
- `CELERY_RESULT_BACKEND`: result backend URL. Defaults to `REDIS_URL`, or local Redis database 2.
- `SDIX_CELERY_TASK_SOFT_TIME_LIMIT`: soft task limit, default 240 seconds.
- `SDIX_CELERY_TASK_TIME_LIMIT`: hard task limit, default 300 seconds.

Task messages and results use JSON only. Task results are ignored by default; SDIX persists durable task state in PostgreSQL instead of relying on Redis results. Tasks acknowledge only after execution and are configured to be requeued if a worker is lost. Prefetch is limited to one task per worker to avoid a worker reserving a large queue of work.

Redis is bound to localhost in the development Compose configuration and uses a persistent volume. Production Redis must be private, authenticated/TLS-protected as appropriate, and separately managed; do not expose it publicly.
