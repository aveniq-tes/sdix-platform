import hashlib
import json

from django.db import migrations, models


def backfill_finding_identity_keys(apps, schema_editor):
    Finding = apps.get_model("inspection", "Finding")
    database = schema_editor.connection.alias
    occurrences = {}
    findings = Finding.objects.using(database).order_by("run_id", "id")
    for finding in findings.iterator():
        canonical = json.dumps(
            {
                "code": finding.code,
                "category": finding.category,
                "locator": finding.locator or {},
            },
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            default=str,
        )
        natural_key = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        occurrence_key = (finding.run_id, natural_key)
        occurrence = occurrences.get(occurrence_key, 0)
        occurrences[occurrence_key] = occurrence + 1
        identity_key = natural_key if occurrence == 0 else hashlib.sha256(
            f"{natural_key}:{occurrence}".encode("ascii")
        ).hexdigest()
        Finding.objects.using(database).filter(pk=finding.pk).update(identity_key=identity_key)


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):
    dependencies = [
        ("inspection", "0003_inspectionoutboxevent"),
    ]

    operations = [
        migrations.AddField(
            model_name="inspectionrun",
            name="artifact_storage_key",
            field=models.CharField(blank=True, max_length=512),
        ),
        migrations.AddField(
            model_name="inspectionrun",
            name="artifact_checksum_sha256",
            field=models.CharField(blank=True, max_length=64),
        ),
        migrations.AddField(
            model_name="inspectionrun",
            name="artifact_byte_size",
            field=models.PositiveBigIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="inspectionrun",
            name="verified_sha256",
            field=models.CharField(blank=True, max_length=64),
        ),
        migrations.AddField(
            model_name="inspectionrun",
            name="verified_byte_size",
            field=models.PositiveBigIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="inspectionrun",
            name="lease_token",
            field=models.UUIDField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="finding",
            name="identity_key",
            field=models.CharField(default="", max_length=64),
            preserve_default=False,
        ),
        migrations.RunPython(backfill_finding_identity_keys, noop_reverse),
        migrations.AddConstraint(
            model_name="finding",
            constraint=models.UniqueConstraint(
                fields=("run", "identity_key"),
                name="finding_run_identity_unique",
            ),
        ),
    ]
