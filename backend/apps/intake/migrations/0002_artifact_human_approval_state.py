from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("intake", "0001_initial")]

    operations = [
        migrations.AlterField(
            model_name="artifact",
            name="state",
            field=models.CharField(
                choices=[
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
    ]
