import datetime

import django.utils.timezone
from django.db import migrations, models
from django.db.migrations.exceptions import IrreversibleError


BATCH_SIZE = 500


def backfill_quarantined_scan_events(apps, schema_editor):
    alias = schema_editor.connection.alias
    Artifact = apps.get_model("intake", "Artifact")
    Event = apps.get_model("intake", "ArtifactScanOutboxEvent")

    artifact_ids = (
        Artifact.objects.using(alias)
        .filter(state="quarantined")
        .order_by("pk")
        .values_list("pk", flat=True)
        .iterator(chunk_size=BATCH_SIZE)
    )
    batch = []
    for artifact_id in artifact_ids:
        batch.append(
            Event(
                artifact_id=artifact_id,
                next_attempt_at=django.utils.timezone.now(),
            )
        )
        if len(batch) == BATCH_SIZE:
            Event.objects.using(alias).bulk_create(
                batch, batch_size=BATCH_SIZE, ignore_conflicts=True
            )
            batch.clear()

    if batch:
        Event.objects.using(alias).bulk_create(
            batch, batch_size=BATCH_SIZE, ignore_conflicts=True
        )

    AuditEvent = apps.get_model("audit", "AuditEvent")
    failed_events = (
        Event.objects.using(alias)
        .filter(status__in=["pending", "published"], artifact__state="failed")
        .select_related("artifact__dataset_version__dataset")
        .iterator(chunk_size=BATCH_SIZE)
    )
    for event in failed_events:
        metadata = {
            "reason": "failed_artifact_requires_operator",
            "migration": "0005_intake_scan_outbox_reliability",
            "outbox_event_id": str(event.pk),
        }
        already_audited = AuditEvent.objects.using(alias).filter(
            event_type="artifact.scan.dead_lettered",
            target_type="artifact",
            target_id=str(event.artifact_id),
            metadata__outbox_event_id=str(event.pk),
        ).exists()
        if not already_audited:
            AuditEvent.objects.using(alias).create(
                organization_id=event.artifact.dataset_version.dataset.organization_id,
                actor_id=None,
                event_type="artifact.scan.dead_lettered",
                target_type="artifact",
                target_id=str(event.artifact_id),
                metadata=metadata,
            )

    # Give pre-upgrade publications a grace lease so old worker processes can
    # drain before recovery starts requeueing them.
    Event.objects.using(alias).filter(
        status="published", lease_expires_at__isnull=True
    ).update(
        lease_expires_at=django.utils.timezone.now() + datetime.timedelta(minutes=15)
    )
    Event.objects.using(alias).filter(
        status__in=["pending", "published"], artifact__state="failed"
    ).update(
        status="dead",
        last_error="failed_artifact_requires_operator",
        lease_token=None,
        lease_expires_at=None,
        worker_started_at=None,
    )


def prevent_unsafe_reverse(apps, schema_editor):
    raise IrreversibleError(
        "Intake outbox rows contain operational scan state; preserve the database "
        "and use the intake rollback runbook instead of reversing this migration."
    )


class Migration(migrations.Migration):
    dependencies = [
        ("audit", "0001_initial"),
        ("intake", "0004_artifact_scan_outbox"),
    ]

    operations = [
        migrations.AlterField(
            model_name="artifactscanoutboxevent",
            name="status",
            field=models.CharField(
                choices=[
                    ("pending", "Pending"),
                    ("published", "Published"),
                    ("completed", "Completed"),
                    ("dead", "Dead letter"),
                ],
                default="pending",
                max_length=16,
            ),
        ),
        migrations.AddField(
            model_name="artifactscanoutboxevent",
            name="worker_attempts",
            field=models.PositiveSmallIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="artifactscanoutboxevent",
            name="delivery_attempts",
            field=models.PositiveSmallIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="artifactscanoutboxevent",
            name="worker_started_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="artifactscanoutboxevent",
            name="lease_expires_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="artifactscanoutboxevent",
            name="lease_token",
            field=models.UUIDField(blank=True, null=True),
        ),
        migrations.AddIndex(
            model_name="artifactscanoutboxevent",
            index=models.Index(
                fields=["status", "lease_expires_at"],
                name="intake_scan_lease_due_idx",
            ),
        ),
        migrations.RunPython(
            backfill_quarantined_scan_events,
            reverse_code=prevent_unsafe_reverse,
        ),
    ]