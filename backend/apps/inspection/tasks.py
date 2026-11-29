from celery import shared_task


@shared_task(name="sdix.worker.healthcheck")
def worker_healthcheck():
    """Small operational task used to verify queue and worker connectivity."""
    return "ok"
