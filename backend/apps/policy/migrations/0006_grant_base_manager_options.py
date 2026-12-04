from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("policy", "0005_accessgrant_research_action_choice"),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="accessgrant",
            options={"base_manager_name": "objects", "ordering": ["-created_at"]},
        ),
        migrations.AlterModelOptions(
            name="grantevent",
            options={"base_manager_name": "objects", "ordering": ["-created_at", "-id"]},
        ),
    ]