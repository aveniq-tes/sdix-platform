# SDIX Engineering Roadmap

## Milestone 0 — Bootstrap
- [x] Repository baseline, Django scaffold, health endpoint
- [x] CI workflow authored
- [ ] Codespaces verification
- [ ] CI run verified

## Milestone 1 — Tenant and dataset registry
- [x] Organisation and membership models
- [x] Basic roles and tenant-scoped queries
- [x] Dataset metadata API
- [x] Sequential immutable version records (application layer)
- [x] Schema/provenance declaration fields
- [x] Initial automated tests authored
- [x] API-key authentication and scope enforcement implementation
- [x] API-key issue/revoke/expiry lifecycle
- [x] API-key tests authored
- [ ] Tests executed in Codespaces
- [ ] Security review

## Milestone 2 — Secure intake
- [x] Tenant-authenticated upload endpoint
- [x] CSV/JSON/TXT allowlist and limited format validation
- [x] Private quarantine storage with random object names
- [x] Configurable byte limit and streamed SHA-256
- [x] Artifact lifecycle model and state-transition guard
- [x] ClamAV stream scanner adapter and quarantine worker
- [x] Stale scan recovery and fail-closed handling
- [x] Scanner and intake tests authored
- [ ] Runtime verification
- [ ] Live ClamAV integration verified
- [ ] Duplicate detection
- [ ] Sandboxed parsers/resource isolation
- [ ] Production private object storage

## Milestone 3 — Evidence and audit
- [x] Immutable claim/evidence records and claim-evidence links
- [x] Append-only assessment history and scoped review state
- [x] Human-only verification and no self-verification rule
- [x] Tenant-scoped claim/evidence/review APIs
- [x] HTTPS-only external references (no fetching)
- [x] Evidence API tests authored
- [ ] Runtime verification and security review
- [ ] Evidence disclosure policies and file attachments
- [ ] Integrity metadata
- [x] Append-oriented audit events (API/model layer)
- [x] Tenant-scoped audit read API

## Milestone 4 — Rights and policy enforcement
- [x] Purpose/action grant model and subject/version scoping
- [x] Pending/approve/reject/revoke lifecycle events
- [x] Evidence required for grant approval
- [x] Central default-deny policy evaluation service
- [x] Baseline tenant role decisions and sensitive-action grants
- [x] Policy decision records and audit events
- [x] Policy API tests authored
- [ ] Runtime verification and security review
- [ ] Integrate PEP checks into all sensitive data operations

## Milestone 5 — Inspection engine
- [x] Run lifecycle and tenant-scoped API
- [x] Scanner-clean artifact requirement
- [x] CSV/JSON structural and quality profiling
- [x] Missingness, duplicates, type mix, numeric summaries/outliers
- [x] Email/phone pattern findings with raw values redacted
- [x] Finding locators and append-only review events
- [x] Inspection tests authored
- [ ] Runtime verification and resource/security review
- [ ] Background worker for larger datasets
- [ ] Additional formats and cross-field checks

## Milestone 6 — Agent governance
- [ ] Task contracts, tool allow-list, execution limits
- [ ] Policy checks per tool action
- [ ] Prompt-injection-resistant content handling

## Milestone 7 — Trust Passport
- [x] Immutable version-bound snapshot model
- [x] Canonical JSON SHA-256 integrity digest
- [x] Claims, evidence, rights, inspection, security, and audit summaries
- [x] Organisation-restricted visibility only
- [x] Snapshot API and tests authored
- [ ] Runtime verification
- [ ] Disclosure controls and approved public redaction workflow
- [ ] Signature/export verification

## Milestone 8 — Data exchange
- [ ] Discovery, rights-aware listing, request/approval, fulfillment

## Milestone 9 — Production readiness
- [ ] Deployment automation, observability, rate limits
- [ ] Security review and incident process
- [ ] Billing after core reliability

A milestone is not complete until its tests have been run and reviewed.
