import hashlib
import logging

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.intake.models import Artifact


logger = logging.getLogger(__name__)
FORMAT_EXTENSIONS = {"csv": ".csv", "json": ".json", "txt": ".txt"}


def _destination_key(artifact):
    extension = FORMAT_EXTENSIONS.get(artifact.detected_format)
    if extension is None:
        raise ValueError("unsupported_detected_format")

    organization_id = artifact.dataset_version.dataset.organization_id
    dataset_id = artifact.dataset_version.dataset_id
    version_id = artifact.dataset_version_id
    return (
        f"organizations/{organization_id}/datasets/{dataset_id}/"
        f"versions/{version_id}/{artifact.pk.hex}{extension}"
    )


def _digest_object(storage, name):
    digest = hashlib.sha256()
    size = 0
    with storage.open(name, "rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            size += len(chunk)
            digest.update(chunk)
    return size, digest.hexdigest()


class Command(BaseCommand):
    help = (
        "Resumable migration of legacy pending/ artifact keys into tenant-scoped "
        "private storage. Defaults to a dry run."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--execute",
            action="store_true",
            help="Copy and verify objects, then update database references.",
        )
        parser.add_argument(
            "--database", default="default", help="Database alias to use."
        )
        parser.add_argument(
            "--batch-size", type=int, default=100, help="Rows to iterate per batch."
        )

    def handle(self, *args, **options):
        batch_size = options["batch_size"]
        if not 1 <= batch_size <= 1000:
            raise CommandError("--batch-size must be between 1 and 1000.")

        database = options["database"]
        queryset = (
            Artifact.objects.using(database)
            .filter(file__startswith="pending/")
            .select_related("dataset_version__dataset")
            .order_by("pk")
        )
        stats = {
            "eligible": queryset.count(),
            "copied": 0,
            "reused": 0,
            "migrated": 0,
            "already_migrated": 0,
            "failed": 0,
        }

        if options["execute"]:
            for artifact in queryset.iterator(chunk_size=batch_size):
                try:
                    result, copied = self._migrate_artifact(artifact, database)
                    if result == "already_migrated":
                        stats["already_migrated"] += 1
                    else:
                        stats["migrated"] += 1
                        stats["reused"] += int(result == "reused")
                    stats["copied"] += int(copied)
                except Exception as exc:
                    stats["failed"] += 1
                    logger.warning(
                        "Legacy artifact storage migration failed for artifact %s "
                        "(%s).",
                        artifact.pk,
                        type(exc).__name__,
                    )

        mode = "execution" if options["execute"] else "dry-run"
        self.stdout.write(
            "Legacy storage migration %s: %s"
            % (mode, " ".join(f"{key}={value}" for key, value in stats.items()))
        )
        if stats["failed"]:
            raise CommandError(
                f"Legacy storage migration incomplete: {stats['failed']} object(s) "
                "failed copy or verification. References were not changed for those objects."
            )

    def _migrate_artifact(self, artifact, database):
        source_name = artifact.file.name
        destination_name = _destination_key(artifact)
        with transaction.atomic(using=database):
            current = (
                Artifact.objects.using(database)
                .select_for_update()
                .get(pk=artifact.pk)
            )
            if current.file.name == destination_name:
                return "already_migrated", False
            if current.file.name != source_name:
                raise ValueError("artifact_reference_changed")

            storage = current.file.storage
            copied = not storage.exists(destination_name)
            if not copied:
                actual_size, actual_digest = _digest_object(storage, destination_name)
                copied = (
                    actual_size != current.byte_size
                    or actual_digest != current.checksum_sha256
                )
                if copied:
                    storage.delete(destination_name)

            if copied:
                with storage.open(source_name, "rb") as source:
                    saved_name = storage.save(destination_name, source)
                if saved_name != destination_name:
                    raise ValueError("destination_key_conflict")

            actual_size, actual_digest = _digest_object(storage, destination_name)
            if actual_size != current.byte_size:
                if copied:
                    storage.delete(destination_name)
                raise ValueError("destination_size_mismatch")
            if actual_digest != current.checksum_sha256:
                if copied:
                    storage.delete(destination_name)
                raise ValueError("destination_checksum_mismatch")

            updated = Artifact.objects.using(database).filter(
                pk=artifact.pk, file=source_name
            ).update(file=destination_name)
            if not updated:
                latest_name = (
                    Artifact.objects.using(database)
                    .filter(pk=artifact.pk)
                    .values_list("file", flat=True)
                    .first()
                )
                if latest_name == destination_name:
                    return "already_migrated", False
                raise ValueError("artifact_reference_changed")

        return ("migrated" if copied else "reused"), copied