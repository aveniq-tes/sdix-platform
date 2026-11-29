from django.test import SimpleTestCase
from config.celery import app
from apps.inspection.tasks import worker_healthcheck, execute_inspection_task


class CeleryFoundationTests(SimpleTestCase):
    def test_celery_app_uses_json_serialization(self):
        self.assertEqual(app.conf.task_serializer, "json")
        self.assertEqual(app.conf.accept_content, ["json"])

    def test_worker_healthcheck_task_is_registered(self):
        self.assertEqual(worker_healthcheck.name, "sdix.worker.healthcheck")
        self.assertEqual(worker_healthcheck.run(), "ok")

    def test_tasks_are_configured_for_late_acknowledgement(self):
        self.assertTrue(app.conf.task_acks_late)
        self.assertTrue(app.conf.task_reject_on_worker_lost)
        self.assertEqual(app.conf.worker_prefetch_multiplier, 1)

    def test_inspection_task_uses_dedicated_queue(self):
        self.assertEqual(execute_inspection_task.name, "sdix.inspection.execute")
        self.assertEqual(app.conf.task_routes["sdix.inspection.execute"]["queue"], "inspections")
