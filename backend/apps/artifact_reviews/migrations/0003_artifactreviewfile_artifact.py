from django.db import migrations, models
import django.db.models.deletion


def block_legacy_unbound_reviews(apps, schema_editor):
    alias = schema_editor.connection.alias
    Review = apps.get_model("artifact_reviews", "ArtifactReview")
    ReviewFile = apps.get_model("artifact_reviews", "ArtifactReviewFile")
    ReviewEvent = apps.get_model("artifact_reviews", "ArtifactReviewEvent")
    pending = Review.objects.using(alias).filter(status="review_pending")
    for review in pending.iterator():
        files = ReviewFile.objects.using(alias).filter(review_id=review.pk)
        if files.exists() and not files.filter(artifact__isnull=True).exists():
            continue
        previous_status = review.status
        Review.objects.using(alias).filter(pk=review.pk).update(status="blocked")
        ReviewEvent.objects.using(alias).create(
            review_id=review.pk,
            actor_id=review.created_by_id,
            event_type="migration_blocked_unbound",
            from_status=previous_status,
            to_status="blocked",
            reason="Legacy review lacked a complete durable intake artifact binding; approval was disabled.",
            manifest_sha256=review.manifest_sha256,
            metadata={"reason_code": "missing_intake_artifact_binding"},
        )


class Migration(migrations.Migration):
    dependencies = [
        ("artifact_reviews", "0002_artifactreviewfile"),
        ("intake", "0002_artifact_human_approval_state"),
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
        migrations.RunPython(block_legacy_unbound_reviews, migrations.RunPython.noop),
    ]
