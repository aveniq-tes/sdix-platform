from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("policy", "0004_policychangesimulation"),
    ]

    operations = [
        migrations.AlterField(
            model_name="accessgrant",
            name="action",
            field=models.CharField(
                choices=[
                    ("dataset.read", "Read data"),
                    ("dataset.download", "Download data"),
                    ("model.train", "Train model"),
                    ("model.fine_tune", "Fine-tune model"),
                    ("model.evaluate", "Evaluate model"),
                    ("model.inference", "Inference"),
                    ("dataset.publish", "Publish data"),
                    ("dataset.redistribute", "Redistribute data"),
                    ("dataset.external_share", "Share externally"),
                    ("dataset.transform", "Transform data"),
                    ("research.execute", "Execute research"),
                ],
                max_length=32,
            ),
        ),
    ]
