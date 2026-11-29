from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("artifact_reviews", "0002_artifactreviewfile"),
        ("intake", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="artifactreviewfile",
            name="artifact",
            field=models.OneToOneField(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="review_file",
                to="intake.artifact",
            ),
        ),
    ]
