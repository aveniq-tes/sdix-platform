from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("intake", "0006_intake_scan_outbox_backfill"),
    ]

    operations = [
        migrations.AlterField(
            model_name="artifact",
            name="state",
            field=models.CharField(
                choices=[
                    ("uploading", "Upload reserved"),
                    ("quarantined", "Quarantined"),
                    ("scanning", "Scanning"),
                    ("clean", "Scanner cleared"),
                    ("approved", "Human approved"),
                    ("rejected", "Rejected"),
                    ("failed", "Failed"),
                ],
                default="quarantined",
                max_length=16,
            ),
        ),
        migrations.AddField(
            model_name="artifact",
            name="upload_token",
            field=models.UUIDField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="artifact",
            name="upload_lease_expires_at",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddIndex(
            model_name="artifact",
            index=models.Index(
                fields=["state", "upload_lease_expires_at"],
                name="intake_upload_lease_idx",
            ),
        ),
    ]
