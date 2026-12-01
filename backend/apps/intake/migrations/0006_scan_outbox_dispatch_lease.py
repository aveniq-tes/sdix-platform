from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("intake", "0005_artifact_scan_token"),
    ]

    operations = [
        migrations.AddField(
            model_name="artifactscanoutboxevent",
            name="dispatching_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AlterField(
            model_name="artifactscanoutboxevent",
            name="status",
            field=models.CharField(
                choices=[
                    ("pending", "Pending"),
                    ("dispatching", "Dispatching"),
                    ("published", "Published"),
                    ("dead", "Dead letter"),
                ],
                default="pending",
                max_length=16,
            ),
        ),
    ]
