import uuid
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("research_execution", "0002_executionattempt_executionevent")]

    operations = [
        migrations.CreateModel(
            name="ExecutorCredential",
            fields=[
                ("id", models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)),
                ("name", models.CharField(max_length=120)),
                ("prefix", models.CharField(max_length=24, unique=True)),
                ("secret_sha256", models.CharField(max_length=64, unique=True)),
                ("enabled", models.BooleanField(default=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("last_used_at", models.DateTimeField(null=True, blank=True)),
                ("revoked_at", models.DateTimeField(null=True, blank=True)),
            ],
            options={"ordering": ["-created_at"]},
        ),
    ]
