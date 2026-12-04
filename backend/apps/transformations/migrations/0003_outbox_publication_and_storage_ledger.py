import django.db.models.deletion
import uuid

from django.db import migrations, models


def backfill_publication_counts(apps, schema_editor):
    Outbox = apps.get_model("transformations", "TransformationOutboxEvent")
    database = schema_editor.connection.alias
    Outbox.objects.using(database).filter(status="published").update(
        publication_count=1,
        attempts=0,
    )


def backfill_referenced_output_objects(apps, schema_editor):
    Execution = apps.get_model("transformations", "TransformationExecution")
    StorageObject = apps.get_model("transformations", "TransformationStorageObject")
    database = schema_editor.connection.alias
    executions = Execution.objects.using(database).filter(
        output_artifact__isnull=False,
        output_version__isnull=False,
        state="succeeded",
    ).select_related("proposal")
    for execution in executions.iterator():
        artifact = execution.output_artifact
        storage_key = artifact.file.name
        if not storage_key:
            continue
        StorageObject.objects.using(database).create(
            execution_id=execution.pk,
            organization_id=execution.proposal.organization_id,
            attempt=max(execution.attempt_count, 1),
            storage_key=storage_key,
            checksum_sha256=artifact.checksum_sha256,
            byte_size=artifact.byte_size,
            state="referenced",
            artifact_id=artifact.pk,
        )


class Migration(migrations.Migration):
    dependencies = [
        ("intake", "0006_intake_scan_outbox_backfill"),
        ("transformations", "0002_transformationexecution_execution_policy_decision_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="transformationoutboxevent",
            name="publication_count",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AlterField(
            model_name="transformationoutboxevent",
            name="status",
            field=models.CharField(
                choices=[
                    ("pending", "Pending"),
                    ("published", "Published"),
                    ("consumed", "Consumed"),
                    ("dead", "Dead letter"),
                ],
                default="pending",
                max_length=16,
            ),
        ),
        migrations.RunPython(backfill_publication_counts, migrations.RunPython.noop),
        migrations.CreateModel(
            name="TransformationStorageObject",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("attempt", models.PositiveSmallIntegerField()),
                ("storage_key", models.CharField(max_length=512, unique=True)),
                ("checksum_sha256", models.CharField(max_length=64)),
                ("byte_size", models.PositiveBigIntegerField()),
                (
                    "state",
                    models.CharField(
                        choices=[
                            ("prepared", "Prepared"),
                            ("stored", "Stored"),
                            ("referenced", "Referenced"),
                            ("reconciled", "Reconciled"),
                        ],
                        default="prepared",
                        max_length=16,
                    ),
                ),
                ("last_error", models.CharField(blank=True, max_length=80)),
                ("reconciled_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "artifact",
                    models.OneToOneField(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="transformation_storage_object",
                        to="intake.artifact",
                    ),
                ),
                (
                    "execution",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="storage_objects",
                        to="transformations.transformationexecution",
                    ),
                ),
                (
                    "organization",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="transformation_storage_objects",
                        to="organizations.organization",
                    ),
                ),
            ],
            options={
                "ordering": ["created_at"],
                "indexes": [
                    models.Index(fields=["state", "created_at"], name="transform_store_reconcile_idx"),
                ],
                "constraints": [
                    models.UniqueConstraint(
                        fields=("execution", "attempt"),
                        name="transform_storage_attempt_uniq",
                    ),
                ],
            },
        ),
        migrations.RunPython(backfill_referenced_output_objects, migrations.RunPython.noop),
    ]