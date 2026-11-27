# SDIX Engineering Roadmap

## Milestone 0 — Bootstrap
- [x] Repository baseline, Django scaffold, health endpoint
- [x] CI workflow authored
- [ ] Codespaces verification
- [x] CI dependency, Django, migration, and test checks passed in GitHub Actions (2026-11-27)
- [ ] Local Codespaces test run confirmed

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
- [x] Stable policy reason codes and human-readable decision explanations
- [x] Administrator-only dry-run policy simulation with candidate-grant diagnostics
- [x] Policy simulation audit event and API-key scope
- [x] Regression test for older matching grants beyond the 100-item diagnostic window
- [x] Policy-change simulator: proposed grant and simulated revoke, before/after matrix, impact counts, immutable snapshot and audit event
- [x] Policy-change simulation regression tests (85 total CI tests passed)
- [x] Policy-change simulator verified in GitHub Actions (27 Nov 2026)
- [x] Official OpenLineage Python client network integration test (START + COMPLETE)
- [x] Lineage coverage report: unlinked datasets, incomplete runs, and stale-version mappings
- [x] Trust Passport embeds purpose-specific readiness snapshots and mapped lineage evidence
- [x] 87 tests passed in GitHub Actions (27 Nov 2026)
- [x] Explicit CI test-module discovery and zero-tests guard
- [x] 52 automated tests passed in GitHub Actions (2026-11-27)
- [ ] Integrate PEP checks into all sensitive data operations
- [ ] Security review of grant matching and policy simulation

## Milestone 5 — Inspection engine
- [x] Run lifecycle and tenant-scoped API
- [x] Scanner-clean artifact requirement
- [x] CSV/JSON structural and quality profiling
- [x] Missingness, duplicates, type mix, numeric summaries/outliers
- [x] Email/phone pattern findings with raw values redacted
- [x] Finding locators and append-only review events
- [ ] Background worker for larger datasets
- [ ] Additional formats and cross-field checks
- [ ] Runtime verification and resource/security review

## Milestone 6 — Dataset readiness assessment
- [x] Purpose-specific, version-bound assessment profiles
- [x] Join scan state, inspection findings, evidence-backed claims, and rights simulation
- [x] Distinguish eligible, conditional, human-review, blocked, and insufficient-evidence outcomes
- [x] Immutable, checksummed assessment snapshots
- [x] Tenant-scoped API and regression tests

## Milestone 7 — OpenLineage interoperability
- [x] OpenLineage event schema-compatible ingestion (START/RUNNING/COMPLETE/FAIL/ABORT/OTHER)
- [x] Tenant-bound API-key ingestion and scoped permissions
- [x] Idempotent event hashing
- [x] Job/run/event and external dataset observation records
- [x] Facet value redaction (names and hashes only)
- [x] Owner/admin external-to-SDIX dataset mapping with append-only history
- [x] Tenant-scoped lineage query API and regression tests
- [x] CI: 77 tests passed (27 Nov 2026)
- [ ] Integration test using the official Python client against a live endpoint
- [ ] Automated mapping suggestions and lineage coverage report

## Milestone 8 — Agent governance
- [ ] Task contracts, tool allow-list, execution limits
- [ ] Policy checks per tool action
- [ ] Prompt-injection-resistant content handling

## Milestone 9 — Trust Passport
- [x] Immutable version-bound snapshot model
- [x] Canonical JSON SHA-256 integrity digest
- [x] Claims, evidence, rights, inspection, security, and audit summaries
- [x] Organisation-restricted visibility only
- [ ] Disclosure controls and approved public redaction workflow
- [ ] Signature/export verification

## Milestone 10 — Data exchange
- [ ] Discovery, rights-aware listing, request/approval, fulfillment

## Milestone 11 — Production readiness
- [ ] PostgreSQL and production private object storage
- [ ] Deployment automation, observability, rate limits
- [ ] Security review and incident process
- [ ] Billing after core reliability

A milestone is not complete until its tests have been run and reviewed.
