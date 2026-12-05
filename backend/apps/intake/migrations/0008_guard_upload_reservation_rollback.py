from django.db import migrations
from django.db.migrations.exceptions import IrreversibleError


def noop_forward(apps, schema_editor):
    """Keep the migration forward-compatible without changing stored data."""
    return None


def prevent_rollback_with_active_uploads(apps, schema_editor):
    """Do not remove reservation fields while uploads still depend on them."""
    Artifact = apps.get_model("intake", "Artifact")
    alias = schema_editor.connection.alias

    if Artifact.objects.using(alias).filter(state="uploading").exists():
        raise IrreversibleError(
            "Cannot reverse intake upload reservations while UPLOADING artifacts exist. "
            "Allow the recovery task to settle every reservation to QUARANTINED or FAILED, "
            "verify the stored objects, and retry the rollback."
        )


class Migration(migrations.Migration):
    dependencies = [
        ("intake", "0007_artifact_upload_reservations"),
    ]

    operations = [
        migrations.RunPython(
            noop_forward,
            reverse_code=prevent_rollback_with_active_uploads,
        ),
    ]
