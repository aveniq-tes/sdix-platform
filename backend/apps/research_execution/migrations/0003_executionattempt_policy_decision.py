from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("research_execution", "0002_executionattempt_executionevent"),
        ("policy", "0005_accessgrant_research_action_choice"),
    ]

    operations = [
        migrations.AddField(
            model_name="executionattempt",
            name="policy_decision",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="research_execution_attempts",
                to="policy.policydecision",
            ),
        ),
        migrations.AddField(
            model_name="executionattempt",
            name="purpose",
            field=models.CharField(blank=True, max_length=32),
        ),
    ]
