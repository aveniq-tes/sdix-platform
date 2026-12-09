# Security findings and release evidence register

This register records known limitations and operational controls for the
security-assurance/reliability phase. Passing tests do not establish that the
service is production-secure. Reassess owners and evidence before every release.

| ID | Severity | Finding / residual risk | Status | Release condition |
| --- | --- | --- | --- | --- |
| SEC-001 | Medium | Both admin login paths now require a confirmed TOTP factor or one-time recovery code, but production key provisioning, administrator enrollment, recovery-code handling, and encryption-key rotation remain operator responsibilities. Google OAuth is only the first factor. | Code mitigated; rollout validation required | Inject the stable MFA key from the secret manager, verify every admin enrolls before use, rehearse audited reset/recovery, and retain an approved key-loss/reset procedure. |
| SEC-002 | High | Database triggers and least-privilege roles are implemented in migrations/runbooks, but production role ownership and credentials are deployment-specific. | Operational validation required | Apply the role procedure in staging and production, verify the runtime principal is not an owner/superuser and cannot update/delete/truncate protected history. |
| SEC-003 | High | No provider-specific production backup/restore rehearsal has been executed in this repository. | Open | Deployment owner must attach successful PostgreSQL and object-store restore evidence with measured RPO/RTO before release. |
| SEC-004 | Medium | No reverse proxy is defined in this repository; upstream request limits cannot be enforced by application code alone for chunked/buffered traffic. | Operational validation required | Configure the actual ingress to match the total body cap and test below/above-limit behavior. |
| SEC-005 | Medium | Live S3-compatible behavior is exercised in CI with RustFS, but provider-specific IAM, KMS, object versioning, and replication policies are not validated here. | Open | Verify those controls against the production object-store provider and record evidence. |
| SEC-006 | Low | Secret admin URLs are obscurity only and can be discovered or shared. | Mitigated by design | Keep authentication, authorization, CSRF, session limits, and network controls mandatory; never treat path secrecy as a permission check. |

## Release gate

No critical or high finding may be closed solely because automated tests pass.
Each high finding must either be resolved with reproducible evidence or be
explicitly accepted by the accountable security owner with scope, compensating
controls, expiry date, and approver recorded in the release decision. SEC-002
and SEC-003 remain release-blocking until that evidence or acceptance exists.
SEC-001 requires operational verification before the admin URLs are distributed.

## Evidence expected

- PostgreSQL CI output, migration/rollback check, append-only trigger tests,
  runtime role privilege check, and policy/revocation concurrency tests.
- S3-compatible integration test output plus production provider encryption,
  versioning, replication and IAM configuration review.
- Proxy limit smoke test, backup/restore rehearsal, and incident contact/runbook
  confirmation.
- Independent adversarial review findings and resolution/acceptance references.