from django.db import migrations, models
from django.db.migrations.exceptions import IrreversibleError


def preserve_outbox_state(apps, schema_editor):
    # The following data migration owns operational outbox state. Keep this
    # schema migration explicitly irreversible as an additional safeguard.
    return None


def prevent_unsafe_reverse(apps, schema_editor):
    raise IrreversibleError(
        "Intake outbox rows contain operational scan state; preserve the database "
        "and use the intake rollback runbook instead of reversing this migration."
    )


class Migration(migrations.Migration):
    dependencies = [
        ("audit", "0001_initial"),
        ("intake", "0004_artifact_scan_outbox"),
    ]

    operations = [
        migrations.AlterField(
            model_name="artifactscanoutboxevent",
            name="status",
            field=models.CharField(
                choices=[
                    ("pending", "Pending"),
                    ("published", "Published"),
                    ("completed", "Completed"),
                    ("dead", "Dead letter"),
                ],
                default="pending",
                max_length=16,
            ),
        ),
        migrations.AddField(
            model_name="artifactscanoutboxevent",
            name="worker_attempts",
            field=models.PositiveSmallIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="artifactscanoutboxevent",
            name="delivery_attempts",
            field=models.PositiveSmallIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="artifactscanoutboxevent",
            name="worker_started_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="artifactscanoutboxevent",
            name="lease_expires_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="artifactscanoutboxevent",
            name="lease_token",
            field=models.UUIDField(blank=True, null=True),
        ),
        migrations.AddIndex(
            model_name="artifactscanoutboxevent",
            index=models.Index(
                fields=["status", "lease_expires_at"],
                name="intake_scan_lease_due_idx",
            ),
        ),
        migrations.RunPython(
            preserve_outbox_state,
            reverse_code=prevent_unsafe_reverse,
        ),
    ]
