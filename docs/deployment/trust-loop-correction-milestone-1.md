# Trust Loop Correction Milestone 1 — Deployment Notes

This document records the rollout constraints for the artifact-integrity, finding-identity, dispatcher, and private-output-storage corrections. The migrations and workflows have only been exercised on an isolated SQLite test database; this is not production deployment approval.

## Inspection finding identity migration

The unshipped `inspection.0004_finding_run_code_unique` migration now adds a stable `identity_key` derived from finding `code`, `category`, and `locator`, then enforces uniqueness on `(run, identity_key)`. It does not delete or merge findings. Existing rows with the same code in different columns receive different identities; historical exact duplicates are retained and receive deterministic occurrence-suffixed identities in `(run, id)` order.

Before applying this migration to an existing installation:

1. Take and verify the normal database backup, and rehearse the migration on a disposable clone containing representative findings—including repeated codes across columns and exact duplicate legacy rows.
2. Verify the migration state for `inspection.0004_finding_run_code_unique`. This migration file must not be rewritten after an environment has applied the earlier run/code-only version. If that migration was already applied, stop and prepare a forward-only repair migration that inspects the installed constraint and preserves all rows; do not fake the migration or assume the edited source will update an applied schema.
3. Check that the post-migration finding count equals the pre-migration count, every finding has a 64-character identity, and no `(run, identity_key)` pair is duplicated. Confirm distinct column locators and exact legacy duplicates remain present.
4. Measure migration duration and locking against a PostgreSQL staging copy before production. The backfill is additive but updates each existing finding and the new unique constraint can require a table/index lock.

Reversing the migration removes the identity metadata and constraint, but does not delete finding records. Coordinate a rollback with the application version; the identity keys themselves are not retained after reversal.

## Transformation dispatch lifecycle

- `attempts` counts consecutive failed broker publications; a successful publish resets it to zero and increments `publication_count`.
- Successful publication leaves the execution queued and is re-published after a bounded interval until a worker claims it. Worker claim marks the outbox event consumed; duplicate task delivery is fenced by the execution state/lease.
- Twelve consecutive broker failures dead-letter the outbox event, not the execution. The valid execution remains queued. An active organization owner/admin can redrive the event; each redrive is recorded in audit history.
- Broker acceptance is not proof of worker completion. Monitor queued executions, dead letters, publication counts, and worker lease recovery together.

## Private output object lifecycle

An output object has a durable `PREPARED` ledger row before the private storage write, becomes `STORED` after the write, and becomes `REFERENCED` in the same database transaction that creates its artifact/version and completes the execution. The hourly reconciler considers only old `PREPARED`/`STORED` candidates. It retains objects for queued/running executions, objects referenced by any artifact, and objects whose size or SHA-256 does not match the ledger. It deletes only verified, unreferenced objects associated with terminal failed executions, and retains the lifecycle row as `RECONCILED` evidence.

Validate the storage adapter's private ACLs, scanner/outbox operation, broker redrive, reconciliation monitoring, and PostgreSQL transaction/concurrency behavior in a non-production environment before enabling this workflow in production.