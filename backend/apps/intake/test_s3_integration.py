import hashlib
import os
import unittest
import uuid
from types import SimpleNamespace

from botocore.config import Config
from botocore.exceptions import ClientError
from django.core.files.base import ContentFile
from django.test import SimpleTestCase, override_settings

from apps.intake.integrity import verify_artifact_content
from apps.intake.storage import PrivateS3Storage


S3_ENDPOINT_URL = os.getenv("SDIX_TEST_S3_ENDPOINT_URL", "").strip()
S3_ACCESS_KEY = os.getenv("SDIX_TEST_S3_ACCESS_KEY", "")
S3_SECRET_KEY = os.getenv("SDIX_TEST_S3_SECRET_KEY", "")


@unittest.skipUnless(
    S3_ENDPOINT_URL and S3_ACCESS_KEY and S3_SECRET_KEY,
    "Set SDIX_TEST_S3_ENDPOINT_URL and test credentials to run S3 integration tests.",
)
class S3CompatibleArtifactIntegrationTests(SimpleTestCase):
    def setUp(self):
        self.settings_override = override_settings(
            AWS_STORAGE_BUCKET_NAME="sdix-integration-test",
            AWS_S3_REGION_NAME="us-east-1",
            AWS_S3_ENDPOINT_URL=S3_ENDPOINT_URL,
            AWS_S3_ADDRESSING_STYLE="path",
            AWS_S3_ACCESS_KEY_ID=S3_ACCESS_KEY,
            AWS_S3_SECRET_ACCESS_KEY=S3_SECRET_KEY,
            AWS_S3_CLIENT_CONFIG=Config(
                connect_timeout=3,
                read_timeout=10,
                retries={"mode": "standard", "total_max_attempts": 2},
                signature_version="s3v4",
                s3={"addressing_style": "path"},
            ),
            AWS_S3_OBJECT_PARAMETERS={"ServerSideEncryption": "AES256"},
            SDIX_S3_ENCRYPTION="AES256",
            SDIX_S3_KMS_KEY_ID="",
        )
        self.settings_override.enable()
        self.addCleanup(self.settings_override.disable)
        self.storage = PrivateS3Storage()
        self.client = self.storage.connection.meta.client
        self.bucket = self.storage.bucket_name
        try:
            self.client.create_bucket(Bucket=self.bucket)
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") not in {
                "BucketAlreadyExists",
                "BucketAlreadyOwnedByYou",
            }:
                raise
        self.key = f"organizations/ci/datasets/1/versions/1/{uuid.uuid4()}.bin"
        self.addCleanup(self.storage.delete, self.key)

    def test_round_trip_private_object_and_detect_replacement(self):
        original = b"original-object"
        stored_key = self.storage.save(self.key, ContentFile(original))
        self.assertEqual(stored_key, self.key)

        head = self.client.head_object(Bucket=self.bucket, Key=stored_key)
        self.assertEqual(head["ContentLength"], len(original))
        self.assertEqual(head["ServerSideEncryption"], "AES256")
        with self.assertRaises(ValueError):
            self.storage.url(stored_key)

        artifact = SimpleNamespace(
            file=SimpleNamespace(
                name=stored_key,
                open=lambda mode: self.storage.open(stored_key, mode),
            ),
            byte_size=len(original),
            checksum_sha256=hashlib.sha256(original).hexdigest(),
            dataset_version_id=None,
        )
        self.assertEqual(verify_artifact_content(artifact)[:2], (True, "verified"))

        replacement = b"replaced-object"
        self.client.put_object(
            Bucket=self.bucket,
            Key=stored_key,
            Body=replacement,
            ServerSideEncryption="AES256",
        )
        valid, reason, _, _ = verify_artifact_content(artifact)
        self.assertFalse(valid)
        self.assertEqual(reason, "checksum_mismatch")