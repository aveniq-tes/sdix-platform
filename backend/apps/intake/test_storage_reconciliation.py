from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase
from django.utils import timezone

from .services import reconcile_orphaned_artifacts


class FakePrivateStorage:
    def __init__(self, objects):
        self.objects = dict(objects)
        self.fail_listing = False
        self.deleted = []

    def listdir(self, directory):
        if self.fail_listing:
            raise OSError("storage listing unavailable")
        prefix = directory.rstrip("/") + "/"
        directories = set()
        files = []
        for key in self.objects:
            if not key.startswith(prefix):
                continue
            remainder = key[len(prefix):]
            if "/" in remainder:
                directories.add(remainder.split("/", 1)[0])
            else:
                files.append(remainder)
        return sorted(directories), sorted(files)

    def get_modified_time(self, key):
        return self.objects[key]

    def exists(self, key):
        return key in self.objects

    def delete(self, key):
        self.deleted.append(key)
        self.objects.pop(key, None)


class IntakeStorageReconciliationTests(SimpleTestCase):
    def setUp(self):
        self.now = timezone.now()
        self.old = self.now - timedelta(days=3)
        self.recent = self.now - timedelta(hours=2)
        self.old_key = "organizations/17/datasets/23/versions/31/orphan.csv"
        self.referenced_key = "organizations/17/datasets/23/versions/31/referenced.csv"
        self.recent_key = "organizations/18/datasets/24/versions/32/recent.csv"
        self.storage = FakePrivateStorage({
            self.old_key: self.old,
            self.referenced_key: self.old,
            self.recent_key: self.recent,
        })
        self.referenced = {self.referenced_key}
        self.storage_patch = patch(
            "apps.intake.services.quarantine_storage", self.storage
        )
        self.storage_patch.start()
        self.addCleanup(self.storage_patch.stop)
        def artifact_query(**kwargs):
            if "file__in" in kwargs:
                matching = [
                    key for key in kwargs["file__in"] if key in self.referenced
                ]
                return SimpleNamespace(
                    values_list=lambda *args, **options: matching
                )
            return SimpleNamespace(
                exists=lambda: kwargs.get("file") in self.referenced
            )

        self.artifact_query_patch = patch(
            "apps.intake.services.Artifact.objects.filter",
            side_effect=artifact_query,
        )
        self.artifact_filter = self.artifact_query_patch.start()
        self.addCleanup(self.artifact_query_patch.stop)

    def reconcile(self, **kwargs):
        return reconcile_orphaned_artifacts(now=self.now, **kwargs)

    def test_dry_run_reports_old_unreferenced_object_without_deleting(self):
        result = self.reconcile(dry_run=True)

        self.assertEqual(result["scanned"], 3)
        self.assertEqual(result["eligible"], 1)
        self.assertEqual(result["would_delete"], 1)
        self.assertEqual(result["deleted"], 0)
        self.assertEqual(result["sample_keys"], [self.old_key])
        self.assertEqual(self.storage.deleted, [])

    def test_cleanup_deletes_only_old_unreferenced_objects(self):
        result = self.reconcile(dry_run=False)

        self.assertEqual(result["deleted"], 1)
        self.assertEqual(self.storage.deleted, [self.old_key])
        self.assertIn(self.referenced_key, self.storage.objects)
        self.assertIn(self.recent_key, self.storage.objects)

    def test_reference_created_before_delete_is_rechecked(self):
        # Isolate one candidate so this test measures only the reference
        # appearing between the initial scan and the pre-delete recheck.
        self.storage.objects = {self.old_key: self.old}
        calls = {"count": 0}

        def query(**kwargs):
            if "file__in" in kwargs:
                # The initial batched lookup sees no Artifact reference.
                return SimpleNamespace(values_list=lambda *args, **options: [])
            calls["count"] += 1
            return SimpleNamespace(exists=lambda: True)

        with patch("apps.intake.services.Artifact.objects.filter", side_effect=query):
            result = self.reconcile(dry_run=False)

        self.assertEqual(result["deleted"], 0)
        self.assertEqual(result["referenced"], 1)
        self.assertEqual(self.storage.deleted, [])

    def test_listing_failure_prevents_all_deletions(self):
        self.storage.fail_listing = True

        result = self.reconcile(dry_run=False)

        self.assertEqual(result["errors"], 1)
        self.assertEqual(result["deleted"], 0)
        self.assertEqual(self.storage.deleted, [])

    def test_grace_period_cannot_be_shorter_than_24_hours(self):
        with self.assertRaises(ValueError):
            self.reconcile(
                older_than=timedelta(hours=23),
                dry_run=False,
            )

    def test_batch_limit_is_bounded(self):
        self.storage.objects = {
            f"organizations/99/datasets/1/versions/1/object-{index}.csv": self.old
            for index in range(1005)
        }
        self.referenced = set()

        result = self.reconcile(limit=100000, dry_run=True)

        self.assertEqual(result["scanned"], 1005)
        self.assertEqual(result["eligible"], 1005)
        self.assertEqual(result["would_delete"], 1000)

        reference_lookups = [
            call for call in self.artifact_filter.call_args_list
            if "file__in" in call.kwargs
        ]
        self.assertEqual(len(reference_lookups), 3)
        self.assertEqual(
            [len(call.kwargs["file__in"]) for call in reference_lookups],
            [500, 500, 5],
        )


class IntakeOrphanCleanupRoutingTests(SimpleTestCase):
    def test_scheduled_cleanup_task_is_routed_to_consumed_operations_queue(self):
        from django.conf import settings

        task_name = "sdix.intake.reconcile_orphaned_artifacts"
        schedule = settings.CELERY_BEAT_SCHEDULE[
            "reconcile-orphaned-intake-artifacts-every-six-hours"
        ]

        self.assertEqual(schedule["task"], task_name)
        self.assertEqual(settings.CELERY_TASK_ROUTES[task_name]["queue"], "inspections")



class IntakeOrphanCleanupTaskGateTests(SimpleTestCase):
    @patch("apps.intake.services.reconcile_orphaned_artifacts")
    def test_task_defaults_to_dry_run(self, reconcile):
        from .tasks import reconcile_orphaned_intake_artifacts_task

        reconcile.return_value = {"deleted": 0, "dry_run": True}
        with patch("django.conf.settings.SDIX_INTAKE_ORPHAN_CLEANUP_ENABLED", False), patch(
            "django.conf.settings.SDIX_INTAKE_ORPHAN_GRACE_HOURS", 48
        ):
            result = reconcile_orphaned_intake_artifacts_task.run()

        self.assertTrue(reconcile.call_args.kwargs["dry_run"])
        self.assertFalse(result["cleanup_enabled"])

    @patch("apps.intake.services.reconcile_orphaned_artifacts")
    def test_task_requires_explicit_enablement_for_deletion(self, reconcile):
        from .tasks import reconcile_orphaned_intake_artifacts_task

        reconcile.return_value = {"deleted": 2, "dry_run": False}
        with patch("django.conf.settings.SDIX_INTAKE_ORPHAN_CLEANUP_ENABLED", True), patch(
            "django.conf.settings.SDIX_INTAKE_ORPHAN_GRACE_HOURS", 48
        ):
            result = reconcile_orphaned_intake_artifacts_task.run()

        self.assertFalse(reconcile.call_args.kwargs["dry_run"])
        self.assertTrue(result["cleanup_enabled"])
