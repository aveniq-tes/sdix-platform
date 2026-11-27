from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("policy", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="policydecision",
            name="explanation",
            field=models.CharField(blank=True, max_length=500),
        ),
        migrations.AlterField(
            model_name="policydecision",
            name="policy_version",
            field=models.CharField(default="sdix-policy-0.2", max_length=32),
        ),
    ]
