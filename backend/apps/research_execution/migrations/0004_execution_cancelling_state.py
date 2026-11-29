from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("research_execution", "0003_executorcredential")]

    operations = [
        migrations.AlterField(
            model_name="researchexecution",
            name="state",
            field=models.CharField(
                max_length=16,
                choices=[
                    ("planned", "Planned"), ("queued", "Queued"), ("running", "Running"),
                    ("cancelling", "Cancelling"), ("succeeded", "Succeeded"),
                    ("failed", "Failed"), ("cancelled", "Cancelled"),
                ],
                default="planned",
            ),
        ),
    ]
