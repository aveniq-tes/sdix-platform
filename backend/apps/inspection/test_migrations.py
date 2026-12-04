from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase


class FindingIdentityMigrationTests(TransactionTestCase):
    migrate_from = [("inspection", "0003_inspectionoutboxevent")]
    migrate_to = [("inspection", "0004_finding_run_code_unique")]

    def setUp(self):
        super().setUp()
        executor = MigrationExecutor(connection)
        executor.migrate(self.migrate_from)
        old_apps = executor.loader.project_state(self.migrate_from).apps

        user_model = old_apps.get_model("auth", "User")
        organization_model = old_apps.get_model("organizations", "Organization")
        dataset_model = old_apps.get_model("datasets", "Dataset")
        version_model = old_apps.get_model("datasets", "DatasetVersion")
        artifact_model = old_apps.get_model("intake", "Artifact")
        run_model = old_apps.get_model("inspection", "InspectionRun")
        finding_model = old_apps.get_model("inspection", "Finding")

        user = user_model.objects.create(username="migration-review", password="")
        organization = organization_model.objects.create(name="Migration review", slug="migration-review")
        dataset = dataset_model.objects.create(
            organization=organization,
            name="Legacy findings",
            created_by=user,
        )
        version = version_model.objects.create(
            dataset=dataset,
            version_number=1,
            checksum_sha256="a" * 64,
            byte_size=10,
            created_by=user,
        )
        artifact = artifact_model.objects.create(
            dataset_version=version,
            file="legacy.csv",
            original_filename="legacy.csv",
            detected_format="csv",
            checksum_sha256="a" * 64,
            byte_size=10,
            state="clean",
        )
        run = run_model.objects.create(
            organization=organization,
            dataset_version=version,
            artifact=artifact,
            requested_by=user,
            state="completed",
        )
        self.run_id = run.pk
        for locator in ({"column_index": 0}, {"column_index": 1}, {"column_index": 1}):
            finding_model.objects.create(
                run=run,
                code="quality.high_missingness",
                category="quality",
                severity="high",
                title="High missingness",
                description="Legacy finding retained by migration test.",
                locator=locator,
            )

    def test_migration_preserves_same_code_findings_and_assigns_unique_identity(self):
        executor = MigrationExecutor(connection)
        executor.migrate(self.migrate_to)
        migrated_apps = executor.loader.project_state(self.migrate_to).apps
        finding_model = migrated_apps.get_model("inspection", "Finding")
        findings = list(finding_model.objects.filter(run_id=self.run_id).order_by("id"))

        self.assertEqual(len(findings), 3)
        self.assertEqual({finding.locator["column_index"] for finding in findings}, {0, 1})
        self.assertEqual(len({finding.identity_key for finding in findings}), 3)

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
        super().tearDown()