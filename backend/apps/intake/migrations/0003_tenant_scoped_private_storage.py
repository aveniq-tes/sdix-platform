import apps.intake.models
import apps.intake.storage
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("intake", "0002_artifact_human_approval_state"),
    ]

    operations = [
        migrations.AlterField(
            model_name="artifact",
            name="file",
            field=models.FileField(
                max_length=512,
                storage=apps.intake.storage.quarantine_storage,
                upload_to=apps.intake.models.artifact_upload_to,
            ),
        ),
    ]
