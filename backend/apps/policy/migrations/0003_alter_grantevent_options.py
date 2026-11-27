from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("policy", "0002_policydecision_explanation"),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="grantevent",
            options={"ordering": ["-created_at", "-id"]},
        ),
    ]
