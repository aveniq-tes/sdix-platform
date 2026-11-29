import hashlib
import tempfile
from pathlib import Path

from django.core.files.base import ContentFile

from apps.datasets.models import Dataset, DatasetVersion
from apps.intake.models import Artifact
from apps.intake.storage import quarantine_storage


class ArtifactFixtureMixin:
    def setUp(self):
        super().setUp()
        self._artifact_storage_tmp = tempfile.TemporaryDirectory()
        self._old_storage_location = quarantine_storage._location
        quarantine_storage._location = self._artifact_storage_tmp.name
        quarantine_storage.__dict__.pop("location", None)
        self.addCleanup(self._restore_artifact_storage)

    def _restore_artifact_storage(self):
        quarantine_storage._location = self._old_storage_location
        quarantine_storage.__dict__.pop("location", None)
        self._artifact_storage_tmp.cleanup()

    def make_clean_artifact(self, *, organization, user, path, content=b"hello,world\n"):
        checksum = hashlib.sha256(content).hexdigest()
        dataset = Dataset.objects.create(
            organization=organization, name=f"Dataset {path}", created_by=user
        )
        version = DatasetVersion.objects.create(
            dataset=dataset, version_number=1, label="Upload 1",
            created_by=user, checksum_sha256=checksum, byte_size=len(content),
        )
        artifact = Artifact(
            dataset_version=version, original_filename=Path(path).name,
            detected_format=Path(path).suffix.lstrip(".")[:16],
            checksum_sha256=checksum, byte_size=len(content),
            state=Artifact.State.QUARANTINED, scanner_name="test-scanner",
            scanner_version="1.0", scan_details={"result": "clean"},
        )
        artifact.file.save(Path(path).name, ContentFile(content), save=False)
        artifact.save()
        artifact.state = Artifact.State.SCANNING
        artifact.save(update_fields=["state", "updated_at"])
        artifact.state = Artifact.State.CLEAN
        artifact.save(update_fields=["state", "scanner_name", "scanner_version", "scan_details", "updated_at"])
        record = {
            "path": path, "extension": Path(path).suffix.lower(),
            "size_bytes": len(content), "sha256": checksum,
        }
        return artifact, record
