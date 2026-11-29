import uuid
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("projects", "0001_initial"),
        ("research_activity", "0001_initial"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.CreateModel(
            name="ReproducibilitySnapshot",
            fields=[
                ("id", models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)),
                ("sequence", models.PositiveIntegerField()),
                ("manifest", models.JSONField()),
                ("manifest_sha256", models.CharField(max_length=64)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("created_by", models.ForeignKey(to=settings.AUTH_USER_MODEL, on_delete=django.db.models.deletion.PROTECT, related_name="sdix_reproducibility_snapshots")),
                ("project", models.ForeignKey(to="projects.researchproject", on_delete=django.db.models.deletion.PROTECT, related_name="reproducibility_snapshots")),
            ],
            options={"ordering": ["-sequence"]},
        ),
        migrations.AddConstraint(model_name="reproducibilitysnapshot", constraint=models.UniqueConstraint(fields=("project", "sequence"), name="research_snapshot_project_sequence_uniq")),
        migrations.AddConstraint(model_name="reproducibilitysnapshot", constraint=models.CheckConstraint(condition=models.Q(("sequence__gte", 1)), name="research_snapshot_sequence_positive")),
    ]
