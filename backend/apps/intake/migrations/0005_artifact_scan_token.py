from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("intake", "0004_artifact_scan_outbox"),
    ]

    operations = [
        migrations.AddField(
            model_name="artifact",
            name="scan_token",
            field=models.UUIDField(blank=True, editable=False, null=True),
        ),
    ]
