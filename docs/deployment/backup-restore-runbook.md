# PostgreSQL and artifact-storage backup/restore runbook

This procedure must be exercised against a disposable staging environment before
production data is onboarded. It is not a claim that a provider-specific restore
has been performed. The deployment owner must set and monitor a numeric RPO and
RTO before release.

## Backup requirements

- Enable the PostgreSQL provider's encrypted automated backups and point-in-time
  recovery. Retain a separate logical backup at the organization's approved
  cadence; include `audit_auditevent`, `mini_admin_miniauditlog`, grant history,
  policy decisions and approvals.
- Enable object versioning or equivalent immutable recovery on the private
  artifact bucket, and configure cross-zone/account replication where required.
  Do not expose the bucket publicly.
- Keep database and object-store backup credentials in the backup job's secret
  scope only. Never pass them to web or worker processes.
- Alert on backup job failures, retention gaps, replication lag and storage
  capacity; keep a named on-call owner and provider escalation contacts.

## Take a logical PostgreSQL backup

Run from a secured backup runner that has access to the migration/backup role.
Use the provider's recommended snapshot/PITR mechanism as the primary recovery
source; the logical backup is an additional portable copy.

```powershell
$env:PGPASSWORD = '<secret-manager-injected-password>'
pg_dump --format=custom --no-owner --file='sdix-backup.dump' '<private-postgres-connection-string>'
Remove-Item Env:PGPASSWORD
```

Store the dump in encrypted, access-controlled backup storage. Record its
timestamp, database identifier, schema migration version, and SHA-256 digest in
the backup catalog, not in application audit metadata.

## Restore rehearsal

1. Provision an isolated PostgreSQL database and a private, versioned test
   bucket. Never restore over production during a rehearsal.
2. Restore the selected database snapshot or dump using the migration role.
   Keep the database triggers and constraints in the restored schema.
3. Restore matching object versions into the private test bucket, preserving
   object keys. Set `DATABASE_URL`, `SDIX_S3_BUCKET`, and storage credentials
   only for the rehearsal process.
4. Run `python backend\manage.py check` and `python backend\manage.py showmigrations`;
   confirm no unexpected migrations are pending. Compare row counts for
   organizations, datasets, dataset versions, artifacts and audit/policy
   history against the backup manifest.
5. Verify representative artifacts (including the oldest retained object and
   the latest completed upload) using `apps.intake.integrity.verify_artifact_content`.
   A mismatch is a failed restore: do not publish or promote the restored data.
6. Exercise a read-only API workflow, a policy decision, and an inspection in
   staging. Confirm the restored history is readable and direct mutation of
   protected rows remains rejected.
7. Record elapsed time, missing objects, checksum failures, repaired items,
   restored migration version, and actual RPO/RTO. Fix the backup plan and
   repeat until the service owner accepts the results.

## Suspected corruption or unauthorized mutation

1. Pause artifact publication and worker dispatch; do not enable orphan cleanup
   or overwrite affected objects.
2. Preserve provider audit logs, PostgreSQL logs, storage object versions, and
   relevant SDIX audit events. Restrict access to a named incident responder.
3. Identify affected artifact keys and versions. Verify stored bytes against
   `Artifact.checksum_sha256` and the bound `DatasetVersion` checksum before
   attempting repair.
4. Restore the affected database/object versions into an isolated recovery
   environment first. Never rewrite append-only audit/policy history to make
   counts or state look consistent.
5. Reconcile only through the supported recovery workflow, record the incident
   and operator action, and resume publication after the incident commander
   approves the verification results.

## Acceptance evidence

Attach the completed rehearsal report, provider snapshot identifiers, backup
checksums, recovery duration, integrity results, and approver to the release
record. This repository does not contain production cloud credentials, so the
rehearsal must be performed by the deployment owner in its real provider setup.