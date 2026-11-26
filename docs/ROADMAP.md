# SDIX Engineering Roadmap

## Milestone 0 — Bootstrap
- [x] Repository baseline, Django scaffold, health endpoint
- [ ] Codespaces verification
- [x] CI workflow authored
- [ ] CI run verified

## Milestone 1 — Tenant and dataset registry
- [x] Organisation and membership models
- [x] Basic roles and tenant-scoped queries
- [x] Dataset metadata API
- [x] Sequential immutable version records (application layer)
- [x] Schema/provenance declaration fields
- [x] Initial automated tests authored
- [ ] Tests executed in Codespaces
- [ ] Security review

## Milestone 2 — Secure intake
- [ ] Upload policy, quarantine, content detection
- [ ] SHA-256 fingerprinting and duplicate detection
- [ ] Malware scanner interface
- [ ] Archive/parser resource protections

## Milestone 3 — Evidence and audit
- [ ] Evidence registry and disclosure rules
- [ ] Integrity metadata
- [x] Append-oriented audit events (API/model layer)
- [x] Tenant-scoped audit read API

## Milestone 4 — Rights and policy enforcement
- [ ] Purpose/action grants, centralized policy interface, default-deny
- [ ] Approval/revocation lifecycle and decision audit

## Milestone 5 — Inspection engine
- [ ] Coordinator/run lifecycle and inspector contract
- [ ] Structured-data inspection, findings, evidence locators
- [ ] Human review workflow

## Milestone 6 — Agent governance
- [ ] Task contracts, tool allow-list, execution limits
- [ ] Policy checks per tool action
- [ ] Prompt-injection-resistant content handling

## Milestone 7 — Trust Passport
- [ ] Claim/evidence relations and version lineage
- [ ] Versioned snapshots and disclosure controls

## Milestone 8 — Data exchange
- [ ] Discovery, rights-aware listing, request/approval, fulfillment

## Milestone 9 — Production readiness
- [ ] Deployment automation, observability, rate limits
- [ ] Security review and incident process
- [ ] Billing after core reliability

A milestone is not complete until its tests have been run and reviewed.
