import datetime

import django.utils.timezone
from django.db import migrations
from django.db.migrations.exceptions import IrreversibleError


BATCH_SIZE = 500


def backfill_quarantined_scan_events(apps, schema_editor):
    alias = schema_editor.connection.alias
    Artifact = apps.get_model("intake", "Artifact")
    Event = apps.get_model("intake", "ArtifactScanOutboxEvent")
    AuditEvent = apps.get_model("audit", "AuditEvent")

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

    # Preserve audit provenance when historical FAILED artifacts are moved to
    # dead-letter state. The metadata key makes reruns idempotent.
    failed_events = (
        Event.objects.using(alias)
        .filter(status__in=["pending", "published"], artifact__state="failed")
        .select_related("artifact__dataset_version__dataset")
        .iterator(chunk_size=BATCH_SIZE)
    )
    for event in failed_events:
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
                metadata={
                    "reason": "failed_artifact_requires_operator",
                    "migration": "0006_intake_scan_outbox_backfill",
                    "outbox_event_id": str(event.pk),
                },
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
        "Intake outbox backfill contains operational scan state; preserve the database "
        "and use the intake rollback runbook instead of reversing this migration."
    )


class Migration(migrations.Migration):
    # Each bounded bulk_create is its own transaction. If interrupted, Django
    # leaves this migration unapplied and the next migrate reruns it safely:
    # unique artifact relations plus ignore_conflicts make the backfill idempotent.
    atomic = False

    dependencies = [
        ("intake", "0005_intake_scan_outbox_reliability"),
    ]

    operations = [
        migrations.RunPython(
            backfill_quarantined_scan_events,
            reverse_code=prevent_unsafe_reverse,
        ),
    ]
