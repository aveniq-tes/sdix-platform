import uuid
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("artifact_reviews", "0001_initial")]

    operations = [
        migrations.CreateModel(
            name="ArtifactReviewFile",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("relative_path", models.CharField(max_length=1024)),
                ("extension", models.CharField(max_length=16)),
                ("size_bytes", models.PositiveBigIntegerField()),
                ("sha256", models.CharField(max_length=64)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("review", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="files", to="artifact_reviews.artifactreview")),
            ],
            options={"ordering": ["relative_path"]},
        ),
        migrations.AddConstraint(
            model_name="artifactreviewfile",
            constraint=models.UniqueConstraint(fields=("review", "relative_path"), name="arfile_review_path_unique"),
        ),
        migrations.AddIndex(
            model_name="artifactreviewfile",
            index=models.Index(fields=["review", "created_at"], name="arfile_review_created_idx"),
        ),
    ]
