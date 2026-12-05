# Private artifact storage

SDIX stores uploaded artifacts and transformation outputs in private quarantine. The
storage backend is selected with `SDIX_PRIVATE_STORAGE_BACKEND`.

## Supported backends

- `local`: private filesystem storage. Suitable for development and a single-host
  deployment when the path is persistent, backed up, and mounted at the same path
  for every web and worker process that handles artifacts.
- `s3`: S3-compatible object storage. Recommended when web and worker processes run
  on different hosts or containers, or when the platform needs durable shared storage.

Both backends expose the same Django storage interface. Artifact code uses storage
operations rather than depending on a local filesystem path. Public URL generation
is deliberately disabled for both backends.

## S3-compatible configuration

Install dependencies from the repository's pinned `requirements.txt`, then configure:

```dotenv
SDIX_PRIVATE_STORAGE_BACKEND=s3
SDIX_S3_BUCKET=sdix-private-artifacts
SDIX_S3_REGION=eu-west-1
SDIX_S3_ENDPOINT_URL=
SDIX_S3_ADDRESSING_STYLE=auto
SDIX_S3_ENCRYPTION=AES256
SDIX_S3_KMS_KEY_ID=
```

At startup, SDIX validates the bucket name, requires an explicit region, checks
that the addressing style is one of `auto`, `path`, or `virtual`, and validates
the endpoint URL before the S3 backend is used. Custom endpoints must be absolute
HTTP(S) URLs without embedded credentials, query parameters, or fragments.
HTTPS is mandatory outside DEBUG mode; plain HTTP is accepted only for local
development endpoints. Bucket names must follow the standard 3-63 character
lowercase S3 naming format.

The S3 client uses Signature Version 4, a 5-second connection timeout, a
60-second read timeout, and Botocore standard retries with four total attempts.
These bounds apply to individual SDK requests; the upload reservation and recovery
leases remain separate application-level controls.

For a provider-specific endpoint (for example, an S3-compatible service), set
`SDIX_S3_ENDPOINT_URL` and use the addressing style required by that provider.
Use `SDIX_S3_ENCRYPTION=aws:kms` together with `SDIX_S3_KMS_KEY_ID` when a KMS
key is required.

Do not put cloud access keys in source control or in this template. Prefer workload
identity / instance roles with the minimum permissions needed by the application and
workers. If static credentials are unavoidable, inject them through the deployment
platform's secret manager.

## Required bucket controls

Configure the bucket outside Django with these controls:

1. Block all public access and do not configure a public website endpoint.
2. Keep object ACLs disabled or private. SDIX sets no public ACL.
3. Require TLS for object API requests.
4. Enable provider-side encryption; SDIX requests server-side encryption on writes.
5. Enable object versioning where supported and configure protected backups/retention.
6. Restrict the application role to the required bucket and object prefix. Separate
   operational/backup roles from the application role.
7. Configure lifecycle and deletion policies deliberately; do not automatically
   expire active dataset artifacts.

Configure an incomplete-multipart-upload lifecycle rule so interrupted SDK uploads
do not accumulate indefinitely. Choose its age threshold to exceed the maximum
expected upload duration and operational recovery window.

With bucket versioning enabled, `DeleteObject` normally creates a delete marker;
it does not permanently erase older object versions. Keep `s3:DeleteObjectVersion`
out of the application role. Manage noncurrent-version retention through a separate,
reviewed lifecycle and records-retention policy.

### Application role permissions (AWS S3)

The intake and transformation subsystems share `quarantine_storage`, but use
separate object namespaces: intake artifacts use `organizations/*`, while
transformation candidates use `transformations/*`. For an AWS S3 deployment,
adapt this identity policy and replace the bucket name:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "ListIntakeNamespaceForDryRunReconciliation",
      "Effect": "Allow",
      "Action": ["s3:ListBucket"],
      "Resource": "arn:aws:s3:::sdix-private-artifacts",
      "Condition": {
        "StringLike": {
          "s3:prefix": [
            "organizations",
            "organizations/",
            "organizations/*"
          ]
        }
      }
    },
    {
      "Sid": "ReadWriteIntakeArtifacts",
      "Effect": "Allow",
      "Action": [
        "s3:GetObject",
        "s3:PutObject",
        "s3:AbortMultipartUpload"
      ],
      "Resource": "arn:aws:s3:::sdix-private-artifacts/organizations/*"
    },
    {
      "Sid": "ReadWriteAndReconcileTransformationObjects",
      "Effect": "Allow",
      "Action": [
        "s3:GetObject",
        "s3:PutObject",
        "s3:AbortMultipartUpload",
        "s3:DeleteObject"
      ],
      "Resource": "arn:aws:s3:::sdix-private-artifacts/transformations/*"
    }
  ]
}
```

The list permission is needed by the scheduled intake orphan-reconciliation dry run.
`s3:GetObject` covers object reads and metadata checks (including HEAD), and
`s3:PutObject` covers ordinary and multipart writes. Transformation reconciliation
deletes only verified, unreferenced candidates, so its `transformations/*` statement
includes `s3:DeleteObject`. Add `s3:DeleteObject` to the `organizations/*` statement
only when `SDIX_INTAKE_ORPHAN_CLEANUP_ENABLED=true` has been explicitly approved.
Do not grant ACL permissions: SDIX does not set object ACLs. The application role
does not need bucket administration, bucket-policy changes, versioning
administration, or permanent object-version deletion.

When using a customer-managed KMS key, also grant the application role
`kms:GenerateDataKey` and `kms:Decrypt` on that specific key, and configure the KMS
key policy to allow the role. Multipart SSE-KMS uploads need both permissions.
Do not grant broad KMS access.

For S3-compatible providers, translate these capabilities into the provider's
equivalent bucket and object permissions; AWS IAM policy syntax is not portable.

SDIX does not generate public or presigned download URLs. Any future download API
must perform organization membership, dataset permission, and purpose checks before
streaming an object through the application or issuing a narrowly scoped, short-lived
URL.

## Deployment consistency

Every web process, Celery worker, and maintenance process must use the same backend
and bucket/endpoint configuration. A worker using local storage cannot read an object
written to an unrelated web-server disk. With local storage, all processes must mount
the same durable volume at the configured `SDIX_PRIVATE_UPLOAD_ROOT`.

The supplied Compose worker profile passes the backend configuration to workers and
forwards `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, and `AWS_SESSION_TOKEN`
when they are explicitly injected into the Compose environment. Prefer workload
identity or the deployment platform's secret manager; do not put credentials in
the Compose file, image, or committed environment templates.

## Migrating existing local artifacts

Changing `SDIX_PRIVATE_STORAGE_BACKEND` does not copy existing objects. Do not switch
an installation with existing uploads directly from `local` to `s3`: database rows
will continue to point at their existing storage keys, but the objects will be absent
from the new backend.

A migration must be a separate controlled operation:

1. Pause uploads and background processing.
2. While the current backend is still configured, run
   `python backend/manage.py migrate_legacy_artifact_storage --execute` to move
   any remaining `pending/` Artifact keys to their tenant-scoped
   `organizations/` keys. Resolve every reported failure before continuing.
   This command rekeys objects within the currently configured backend; it does
   not transfer data between local storage and S3.
3. Copy each database-referenced object from the current backend to S3 while
   preserving its exact storage key.
4. Verify copied byte size and SHA-256 against the corresponding Artifact record.
5. Compare the complete set of database-referenced keys with the destination objects.
6. Switch web and worker processes together, then run artifact integrity checks
   and verify transformation execution/reconciliation.
7. Retain the source volume read-only until the destination has been proven and backed up.

The legacy rekey command does not delete its old `pending/` source objects. Keep the
source volume archived through the rollback/retention window and handle those
unreferenced legacy objects through a separate, reviewed cleanup process.

The current application change adds backend support; it does not perform this migration
automatically.

## Durable intake upload reservations

Intake uploads use a database-first reservation lifecycle. Before writing object bytes,
the API commits an `Artifact` row in the `uploading` state with its final immutable
storage key, expected SHA-256/size, a unique fencing token, and a two-hour lease. The
object write happens outside the database transaction. Only after the write succeeds
does a second transaction move the artifact to `quarantined` and create its scan-outbox
event.

A recovery task runs every minute on the `inspections` queue. It claims expired
reservations with a new fencing token, checks whether the object exists, and verifies
its byte size and SHA-256 against the reserved metadata. Verified objects are moved to
quarantine and queued for malware scanning. Missing or invalid objects are marked
`failed` and retained for governed review; transient storage errors are deferred with
a renewed lease. Recovery never deletes the object.

The `Artifact` row is the reservation record, so an object written after a process
crash remains referenced and cannot be mistaken for an orphan by the cleanup task.
The schema change is in migration
`0007_artifact_upload_reservations`; apply it through the deployment migration
procedure before deploying code that uses the new fields and state.

Migration `0008_guard_upload_reservation_rollback` prevents reversing the reservation
schema while any artifact remains in the `uploading` state. For a rollback to code
that predates upload reservations, stop new uploads and keep the compatible
reservation-recovery worker running until every in-flight artifact has settled to
`quarantined` or `failed`; otherwise the older code will leave those rows
unprocessed. Prefer rolling back application code while keeping the additive
database migrations applied. A schema rollback is a separate, higher-risk action:
verify that no upload reservation remains active, and do not remove the reservation
columns while any upload writer or recovery task can still depend on them.

Transformation output candidates continue to use their separate staging and
reconciliation workflow. Monitor reservation recovery, storage errors, and failed
scan/inspection queues, and test backup restoration before production launch.

## Intake orphan reconciliation

This is a last-resort compensating cleanup for objects that have no database
reservation or artifact reference. It is not the normal recovery path for an interrupted
intake request; the durable upload-reservation task handles that lifecycle first.


The intake reconciliation task is scheduled every six hours. It walks only the
application-owned `organizations/` prefix, checks object modification time, and
checks whether each candidate storage key is referenced by an `Artifact` row.

The default configuration is deliberately non-destructive:

```dotenv
SDIX_INTAKE_ORPHAN_CLEANUP_ENABLED=false
SDIX_INTAKE_ORPHAN_GRACE_HOURS=48
```

With cleanup disabled, the task reports eligible objects without deleting them.
Review those reports and confirm that the storage bucket/volume is backed up before
enabling deletion. To enable cleanup, set
`SDIX_INTAKE_ORPHAN_CLEANUP_ENABLED=true`. The grace period cannot be configured
below 24 hours. Each run deletes at most 100 eligible objects by default; the task
accepts a bounded batch size up to 1,000.

The service completes storage enumeration before deleting anything. If directory
listing fails, it deletes nothing. Objects with unreadable modification times are
skipped. Immediately before deletion it checks the database reference again. Local
filesystem paths are checked for symlinks and path escape before traversal and
deletion.

This is a compensating cleanup for objects left behind when an upload writes bytes
but its database transaction does not commit. It does not repair database rows whose
object is missing; missing-object detection remains part of artifact integrity
verification and operational monitoring. A grace period reduces the chance of
racing an unusually slow upload, but cleanup should only be enabled after dry-run
reports and backup/restore procedures have been reviewed.
