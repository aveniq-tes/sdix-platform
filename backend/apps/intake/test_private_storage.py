from datetime import datetime, timezone
import os
import tempfile
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.files.base import ContentFile
from django.test import SimpleTestCase, override_settings

from botocore.config import Config
from botocore.stub import Stubber

from config.storage_config import validate_s3_storage_config

from .models import artifact_upload_to
from .storage import PrivateS3Storage, QuarantineStorage


class ArtifactUploadKeyTests(SimpleTestCase):
    def test_key_uses_tenant_dataset_version_and_artifact_identity(self):
        artifact_id = uuid.uuid4()
        dataset = SimpleNamespace(organization_id=17)
        version = SimpleNamespace(dataset=dataset, dataset_id=23, pk=31)
        artifact = SimpleNamespace(
            dataset_version=version,
            dataset_version_id=31,
            pk=artifact_id,
        )

        key = artifact_upload_to(artifact, "../../customer-secret-name.CSV")

        self.assertEqual(
            key,
            f"organizations/17/datasets/23/versions/31/{artifact_id.hex}.csv",
        )
        self.assertNotIn("customer-secret-name", key)
        self.assertNotIn("..", key)

    def test_key_rejects_unapproved_extensions(self):
        artifact = SimpleNamespace()
        with self.assertRaises(ValidationError):
            artifact_upload_to(artifact, "payload.py")


class QuarantineStorageTests(SimpleTestCase):
    def make_storage(self, root, static_root):
        return override_settings(
            SDIX_PRIVATE_UPLOAD_ROOT=str(root),
            STATIC_ROOT=str(static_root),
        )

    def test_nested_storage_is_private_and_has_no_public_url(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "private"
            static_root = Path(directory) / "static"
            with self.make_storage(root, static_root):
                storage = QuarantineStorage()
                name = "organizations/17/datasets/23/versions/31/object.csv"
                with patch("apps.intake.storage.os.chmod", wraps=os.chmod) as chmod:
                    saved_name = storage._save(name, ContentFile(b"private data"))
                stored_path = Path(storage.path(saved_name))

                self.assertTrue(stored_path.is_file())
                requested_modes = {
                    (Path(call.args[0]), call.args[1])
                    for call in chmod.call_args_list
                }
                self.assertIn((root.resolve(), 0o700), requested_modes)
                self.assertIn((root.resolve() / "organizations", 0o700), requested_modes)
                self.assertIn((stored_path, 0o600), requested_modes)
                if os.name != "nt":
                    self.assertEqual(os.stat(root).st_mode & 0o777, 0o700)
                    self.assertEqual(
                        os.stat(root / "organizations").st_mode & 0o777, 0o700
                    )
                    self.assertEqual(os.stat(stored_path).st_mode & 0o777, 0o600)
                with self.assertRaises(ValueError):
                    storage.url(saved_name)

    def test_storage_root_inside_static_root_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            static_root = Path(directory) / "static"
            root = static_root / "private"
            with self.make_storage(root, static_root):
                with self.assertRaises(ImproperlyConfigured):
                    QuarantineStorage()

    def test_symlink_storage_root_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            real_root = base / "real-private"
            real_root.mkdir()
            link_root = base / "private-link"
            try:
                link_root.symlink_to(real_root, target_is_directory=True)
            except OSError:
                if os.name != "nt":
                    raise
                link_root.mkdir()
                with self.make_storage(link_root, base / "static"):
                    with patch(
                        "apps.intake.storage.Path.is_symlink",
                        autospec=True,
                        side_effect=lambda path: path == link_root,
                    ) as is_symlink:
                        with self.assertRaises(ImproperlyConfigured):
                            QuarantineStorage()
                        is_symlink.assert_called_once_with(link_root)
                return
            with self.make_storage(link_root, base / "static"):
                with self.assertRaises(ImproperlyConfigured):
                    QuarantineStorage()


class PrivateS3StorageTests(SimpleTestCase):
    @override_settings(
        AWS_STORAGE_BUCKET_NAME="sdix-private-test",
        AWS_DEFAULT_ACL=None,
        AWS_QUERYSTRING_AUTH=False,
        AWS_S3_FILE_OVERWRITE=False,
        AWS_S3_CUSTOM_DOMAIN=None,
        AWS_S3_OBJECT_PARAMETERS={"ServerSideEncryption": "AES256"},
        AWS_S3_REGION_NAME="us-east-1",
        AWS_S3_ENDPOINT_URL=None,
    )
    def test_s3_backend_is_private_and_disables_public_urls(self):
        storage = PrivateS3Storage()

        self.assertEqual(storage.bucket_name, "sdix-private-test")
        self.assertIsNone(storage.default_acl)
        self.assertFalse(storage.querystring_auth)
        self.assertFalse(storage.file_overwrite)
        with self.assertRaises(ValueError):
            storage.url("organizations/17/private.csv")

    @override_settings(AWS_STORAGE_BUCKET_NAME="")
    def test_s3_backend_requires_a_bucket(self):
        with self.assertRaises(ImproperlyConfigured):
            PrivateS3Storage()


    @override_settings(
        AWS_STORAGE_BUCKET_NAME="sdix-private-test",
        AWS_S3_OBJECT_PARAMETERS={
            "ACL": "public-read",
            "GrantFullControl": "uri=http://acs.amazonaws.com/groups/global/AllUsers",
            "GrantRead": "uri=http://acs.amazonaws.com/groups/global/AllUsers",
            "GrantReadACP": "uri=http://acs.amazonaws.com/groups/global/AllUsers",
            "GrantWrite": "uri=http://acs.amazonaws.com/groups/global/AllUsers",
            "GrantWriteACP": "uri=http://acs.amazonaws.com/groups/global/AllUsers",
            "ServerSideEncryption": "aws:kms",
            "SSEKMSKeyId": "alias/unapproved-key",
        },
        SDIX_S3_ENCRYPTION="AES256",
        SDIX_S3_KMS_KEY_ID="",
    )
    def test_security_critical_storage_options_cannot_be_overridden(self):
        storage = PrivateS3Storage(
            default_acl="public-read",
            querystring_auth=True,
            file_overwrite=True,
            custom_domain="cdn.example.test",
        )

        self.assertIsNone(storage.default_acl)
        self.assertFalse(storage.querystring_auth)
        self.assertFalse(storage.file_overwrite)
        self.assertIsNone(storage.custom_domain)
        parameters = storage.get_object_parameters("organizations/17/a.txt")
        self.assertTrue(
            {
                "ACL",
                "GrantFullControl",
                "GrantRead",
                "GrantReadACP",
                "GrantWrite",
                "GrantWriteACP",
            }.isdisjoint(parameters)
        )
        self.assertEqual(parameters, {"ServerSideEncryption": "AES256"})
        write_parameters = storage._get_write_parameters("organizations/17/a.txt")
        self.assertNotIn("ACL", write_parameters)
        self.assertEqual(write_parameters["ServerSideEncryption"], "AES256")
    @override_settings(
        AWS_STORAGE_BUCKET_NAME="sdix-private-test",
        AWS_S3_OBJECT_PARAMETERS={},
        SDIX_S3_ENCRYPTION="aws:kms",
        SDIX_S3_KMS_KEY_ID="alias/sdix-artifacts",
    )
    def test_private_s3_enforces_the_configured_kms_key(self):
        storage = PrivateS3Storage()
        self.assertEqual(
            storage.get_object_parameters("organizations/17/a.txt"),
            {
                "ServerSideEncryption": "aws:kms",
                "SSEKMSKeyId": "alias/sdix-artifacts",
            },
        )



    @override_settings(
        AWS_STORAGE_BUCKET_NAME="sdix-private-test",
        AWS_S3_REGION_NAME="eu-central-1",
        AWS_S3_ENDPOINT_URL="https://objects.example.test",
        AWS_S3_ADDRESSING_STYLE="path",
        AWS_S3_ACCESS_KEY_ID="test-access-key",
        AWS_S3_SECRET_ACCESS_KEY="test-secret-key",
        AWS_S3_OBJECT_PARAMETERS={"ServerSideEncryption": "AES256"},
        AWS_S3_CLIENT_CONFIG=Config(
            connect_timeout=5,
            read_timeout=60,
            retries={"mode": "standard", "total_max_attempts": 4},
            signature_version="s3v4",
            s3={"addressing_style": "path"},
        ),
    )
    def test_s3_client_uses_endpoint_region_retry_and_encryption_config(self):
        storage = PrivateS3Storage()
        client = storage.connection.meta.client

        self.assertEqual(client.meta.endpoint_url, "https://objects.example.test")
        self.assertEqual(client.meta.region_name, "eu-central-1")
        self.assertEqual(client.meta.config.s3["addressing_style"], "path")
        self.assertEqual(client.meta.config.connect_timeout, 5)
        self.assertEqual(client.meta.config.read_timeout, 60)
        self.assertEqual(client.meta.config.retries["mode"], "standard")
        self.assertEqual(client.meta.config.retries["total_max_attempts"], 4)
        self.assertEqual(client.meta.config.signature_version, "s3v4")
        self.assertEqual(
            storage.object_parameters,
            {"ServerSideEncryption": "AES256"},
        )
        self.assertEqual(storage.signature_version, "s3v4")

    @override_settings(
        AWS_STORAGE_BUCKET_NAME="sdix-private-test",
        AWS_S3_REGION_NAME="us-east-1",
        AWS_S3_ACCESS_KEY_ID="test-access-key",
        AWS_S3_SECRET_ACCESS_KEY="test-secret-key",
    )
    def test_s3_listdir_enumerates_only_the_requested_prefix(self):
        storage = PrivateS3Storage()
        client = storage.connection.meta.client
        stubber = Stubber(client)
        stubber.add_response(
            "list_objects",
            {
                "IsTruncated": False,
                "Name": "sdix-private-test",
                "Prefix": "organizations/17/",
                "Delimiter": "/",
                "MaxKeys": 1000,
                "CommonPrefixes": [
                    {"Prefix": "organizations/17/datasets/"}
                ],
                "Contents": [
                    {
                        "Key": "organizations/17/manifest.csv",
                        "LastModified": datetime(2025, 1, 1, tzinfo=timezone.utc),
                        "ETag": '"private-etag"',
                        "Size": 128,
                        "StorageClass": "STANDARD",
                    }
                ],
            },
            {
                "Bucket": "sdix-private-test",
                "Delimiter": "/",
                "Prefix": "organizations/17/",
            },
        )

        with stubber:
            self.assertEqual(
                storage.listdir("organizations/17"),
                (["datasets"], ["manifest.csv"]),
            )

    @override_settings(
        AWS_STORAGE_BUCKET_NAME="sdix-private-test",
        AWS_S3_REGION_NAME="us-east-1",
        AWS_S3_ACCESS_KEY_ID="test-access-key",
        AWS_S3_SECRET_ACCESS_KEY="test-secret-key",
        AWS_S3_OBJECT_PARAMETERS={"ServerSideEncryption": "AES256"},
    )
    def test_s3_exists_and_delete_use_the_expected_private_object_key(self):
        storage = PrivateS3Storage()
        client = storage.connection.meta.client
        object_key = "organizations/17/datasets/23/versions/31/artifact.txt"
        stubber = Stubber(client)
        stubber.add_response(
            "head_object",
            {"ResponseMetadata": {"HTTPStatusCode": 200}},
            {"Bucket": "sdix-private-test", "Key": object_key},
        )
        stubber.add_response(
            "delete_object",
            {"ResponseMetadata": {"HTTPStatusCode": 204}},
            {"Bucket": "sdix-private-test", "Key": object_key},
        )

        with stubber:
            self.assertTrue(storage.exists(object_key))
            storage.delete(object_key)



class S3StorageConfigurationValidationTests(SimpleTestCase):
    def test_default_s3_client_config_has_bounded_timeouts_and_retries(self):
        from django.conf import settings

        client_config = settings.AWS_S3_CLIENT_CONFIG
        self.assertEqual(client_config.connect_timeout, 5)
        self.assertEqual(client_config.read_timeout, 60)
        self.assertEqual(client_config.retries["mode"], "standard")
        self.assertEqual(client_config.retries["total_max_attempts"], 4)
        self.assertEqual(client_config.signature_version, "s3v4")
        self.assertEqual(
            client_config.s3["addressing_style"],
            settings.SDIX_S3_ADDRESSING_STYLE,
        )

    def valid_config(self, **overrides):
        config = {
            "bucket": "sdix-private-artifacts",
            "region": "eu-west-1",
            "endpoint_url": None,
            "addressing_style": "auto",
            "encryption": "AES256",
            "kms_key_id": "",
            "debug": False,
        }
        config.update(overrides)
        validate_s3_storage_config(**config)

    def test_accepts_valid_aws_s3_configuration(self):
        self.valid_config()

    def test_accepts_https_s3_compatible_endpoint_with_path(self):
        self.valid_config(
            endpoint_url="https://objects.example.com/s3",
            addressing_style="path",
        )

    def test_allows_http_endpoint_only_in_debug_mode(self):
        self.valid_config(
            endpoint_url="http://127.0.0.1:9000",
            debug=True,
        )
        with self.assertRaisesMessage(ImproperlyConfigured, "must use HTTPS"):
            self.valid_config(endpoint_url="http://objects.example.com")

    def test_rejects_invalid_bucket_names(self):
        for bucket in ("SDIX-Bucket", "ab", "bad..bucket", "192.168.1.1"):
            with self.subTest(bucket=bucket):
                with self.assertRaises(ImproperlyConfigured):
                    self.valid_config(bucket=bucket)

    def test_requires_region(self):
        with self.assertRaisesMessage(ImproperlyConfigured, "SDIX_S3_REGION"):
            self.valid_config(region="")

    def test_rejects_unknown_addressing_style(self):
        with self.assertRaisesMessage(
            ImproperlyConfigured, "SDIX_S3_ADDRESSING_STYLE"
        ):
            self.valid_config(addressing_style="magic")

    def test_rejects_malformed_or_unsafe_endpoint_urls(self):
        invalid_endpoints = (
            "objects.example.com",
            "ftp://objects.example.com",
            "https://user:secret@objects.example.com",
            "https://objects.example.com?token=secret",
            "https://objects.example.com#fragment",
        )
        for endpoint in invalid_endpoints:
            with self.subTest(endpoint=endpoint):
                with self.assertRaises(ImproperlyConfigured):
                    self.valid_config(endpoint_url=endpoint)

    def test_validates_kms_key_and_rejects_unused_kms_key(self):
        self.valid_config(encryption="aws:kms", kms_key_id="alias/sdix-artifacts")
        with self.assertRaisesMessage(ImproperlyConfigured, "SDIX_S3_KMS_KEY_ID"):
            self.valid_config(encryption="aws:kms", kms_key_id="")
        with self.assertRaisesMessage(ImproperlyConfigured, "must be empty"):
            self.valid_config(kms_key_id="alias/unused")
