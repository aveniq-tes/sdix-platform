import hashlib
import io
import uuid
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.management import call_command, CommandError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from rest_framework.test import APIClient

from apps.datasets.models import Dataset
from apps.organizations.models import Membership, Organization
from .models import Artifact


User = get_user_model()


class LegacyArtifactStorageMigrationTests(TestCase):
    payload = b"name,value\nalpha,1\n"

    def setUp(self):
        self.user = User.objects.create_user(
            username="legacy-storage-owner", password="Strong-password-123"
        )
        self.organization = Organization.objects.create(
            name="Legacy Storage Lab", slug="legacy-storage-lab"
        )
        Membership.objects.create(
            organization=self.organization, user=self.user, role="owner"
        )
        self.dataset = Dataset.objects.create(
            organization=self.organization,
            name="Legacy storage dataset",
            created_by=self.user,
        )
        client = APIClient()
        client.force_authenticate(self.user)
        response = client.post(
            f"/api/v1/datasets/{self.dataset.pk}/uploads/",
            {"file": SimpleUploadedFile("customer-secret.csv", self.payload)},
            format="multipart",
        )
        self.assertEqual(response.status_code, 201)
        self.artifact = Artifact.objects.get(pk=response.data["artifact_id"])
        self.storage = self.artifact.file.storage
        self.original_name = self.artifact.file.name
        self.addCleanup(self.storage.delete, self.original_name)

    def use_legacy_key(self):
        legacy_name = f"pending/{uuid.uuid4().hex}.csv"
        saved_name = self.storage.save(legacy_name, ContentFile(self.payload))
        self.assertEqual(saved_name, legacy_name)
        self.storage.delete(self.original_name)
        self.storage.delete(self.destination_name())
        Artifact.objects.filter(pk=self.artifact.pk).update(file=legacy_name)
        self.artifact.refresh_from_db()
        self.addCleanup(self.storage.delete, legacy_name)
        return legacy_name

    def run_migration(self, execute=False):
        output = io.StringIO()
        options = {"stdout": output}
        if execute:
            options["execute"] = True
        call_command("migrate_legacy_artifact_storage", **options)
        return output.getvalue()

    def destination_name(self):
        version = self.artifact.dataset_version
        return (
            f"organizations/{self.organization.pk}/datasets/{self.dataset.pk}/"
            f"versions/{version.pk}/{self.artifact.pk.hex}.csv"
        )

    def test_dry_run_does_not_copy_or_change_the_database_reference(self):
        legacy_name = self.use_legacy_key()

        output = self.run_migration()

        self.artifact.refresh_from_db()
        self.assertIn("eligible=1", output)
        self.assertEqual(self.artifact.file.name, legacy_name)
        self.assertTrue(self.storage.exists(legacy_name))
        self.assertFalse(self.storage.exists(self.destination_name()))

    def test_successful_migration_verifies_content_and_preserves_original(self):
        legacy_name = self.use_legacy_key()

        output = self.run_migration(execute=True)

        self.artifact.refresh_from_db()
        destination = self.artifact.file.name
        self.assertIn("copied=1", output)
        self.assertEqual(destination, self.destination_name())
        self.assertTrue(self.storage.exists(legacy_name))
        with self.storage.open(destination, "rb") as copied:
            contents = copied.read()
        self.assertEqual(len(contents), self.artifact.byte_size)
        self.assertEqual(hashlib.sha256(contents).hexdigest(), self.artifact.checksum_sha256)
        self.assertEqual(contents, self.payload)
        self.assertNotIn("customer-secret", destination)
        self.addCleanup(self.storage.delete, destination)

    def test_checksum_mismatch_does_not_change_the_reference_or_delete_source(self):
        legacy_name = self.use_legacy_key()
        Artifact.objects.filter(pk=self.artifact.pk).update(checksum_sha256="0" * 64)

        with self.assertRaises(CommandError):
            self.run_migration(execute=True)

        self.artifact.refresh_from_db()
        self.assertEqual(self.artifact.file.name, legacy_name)
        self.assertTrue(self.storage.exists(legacy_name))

    def test_size_mismatch_does_not_change_the_reference(self):
        legacy_name = self.use_legacy_key()
        Artifact.objects.filter(pk=self.artifact.pk).update(byte_size=len(self.payload) + 1)

        with self.assertRaises(CommandError):
            self.run_migration(execute=True)

        self.artifact.refresh_from_db()
        self.assertEqual(self.artifact.file.name, legacy_name)
        self.assertTrue(self.storage.exists(legacy_name))

    def test_interrupted_copy_is_resumable_when_destination_exists(self):
        legacy_name = self.use_legacy_key()
        real_save = self.storage.save

        def copy_then_interrupt(name, content, max_length=None):
            real_save(
                name,
                ContentFile(self.payload[:4]),
                max_length=max_length,
            )
            raise OSError("private storage detail")

        with patch.object(self.storage, "save", side_effect=copy_then_interrupt):
            with self.assertRaises(CommandError):
                self.run_migration(execute=True)

        self.assertTrue(self.storage.exists(self.destination_name()))
        self.artifact.refresh_from_db()
        self.assertEqual(self.artifact.file.name, legacy_name)

        output = self.run_migration(execute=True)

        self.artifact.refresh_from_db()
        self.assertIn("copied=1", output)
        self.assertEqual(self.artifact.file.name, self.destination_name())
        self.assertTrue(self.storage.exists(legacy_name))

    def test_completed_copy_before_reference_update_is_reused_on_retry(self):
        legacy_name = self.use_legacy_key()
        real_save = self.storage.save

        def copy_then_interrupt(name, content, max_length=None):
            real_save(name, content, max_length=max_length)
            raise OSError("private storage detail")

        with patch.object(self.storage, "save", side_effect=copy_then_interrupt):
            with self.assertRaises(CommandError):
                self.run_migration(execute=True)

        output = self.run_migration(execute=True)

        self.artifact.refresh_from_db()
        self.assertIn("reused=1", output)
        self.assertIn("migrated=1", output)
        self.assertEqual(self.artifact.file.name, self.destination_name())
        self.assertTrue(self.storage.exists(legacy_name))

    def test_repeated_execution_is_idempotent_and_keeps_source(self):
        legacy_name = self.use_legacy_key()

        self.run_migration(execute=True)
        first_destination = Artifact.objects.get(pk=self.artifact.pk).file.name
        second_output = self.run_migration(execute=True)

        self.artifact.refresh_from_db()
        self.assertEqual(self.artifact.file.name, first_destination)
        self.assertIn("eligible=0", second_output)
        self.assertTrue(self.storage.exists(legacy_name))
        self.addCleanup(self.storage.delete, first_destination)