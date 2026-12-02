from django.test import SimpleTestCase
from config.celery import app
from apps.inspection.tasks import worker_healthcheck, execute_inspection_task
from apps.intake.tasks import (
    dispatch_quarantine_scan_outbox_task,
    recover_stale_quarantine_scans_task,
    scan_quarantine_artifact_task,
)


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

    def test_intake_tasks_are_registered_and_routed_to_consumed_queues(self):
        self.assertEqual(scan_quarantine_artifact_task.name, "sdix.intake.scan_artifact")
        self.assertEqual(
            dispatch_quarantine_scan_outbox_task.name,
            "sdix.intake.dispatch_scan_outbox",
        )
        self.assertEqual(
            recover_stale_quarantine_scans_task.name,
            "sdix.intake.recover_stale_scans",
        )
        self.assertIn("sdix.intake.scan_artifact", app.tasks)
        self.assertIn("sdix.intake.dispatch_scan_outbox", app.tasks)
        self.assertIn("sdix.intake.recover_stale_scans", app.tasks)
        self.assertEqual(
            app.conf.task_routes["sdix.intake.scan_artifact"]["queue"], "scanning"
        )
        self.assertEqual(
            app.conf.task_routes["sdix.intake.dispatch_scan_outbox"]["queue"],
            "inspections",
        )
        self.assertEqual(
            app.conf.task_routes["sdix.intake.recover_stale_scans"]["queue"],
            "inspections",
        )

    def test_intake_dispatch_and_recovery_are_scheduled(self):
        schedules = app.conf.beat_schedule
        self.assertIn("dispatch-intake-scan-outbox-every-15-seconds", schedules)
        self.assertIn("recover-stale-intake-scans-every-minute", schedules)
        self.assertEqual(
            schedules["dispatch-intake-scan-outbox-every-15-seconds"]["task"],
            "sdix.intake.dispatch_scan_outbox",
        )
        self.assertEqual(
            schedules["recover-stale-intake-scans-every-minute"]["task"],
            "sdix.intake.recover_stale_scans",
        )
