# SDIX Engineering Roadmap

## Milestone 0 — Bootstrap
- [x] Repository baseline
- [x] Django configuration scaffold
- [x] Health endpoint
- [ ] Developer environment verified in Codespaces
- [ ] Initial CI checks

## Milestone 1 — Identity and tenant foundations
- [ ] Organisation entity
- [ ] Membership and role model
- [ ] Tenant-scoped access helpers
- [ ] Permission tests, including cross-tenant denial

## Milestone 2 — Dataset registry
- [ ] Dataset identity and metadata
- [ ] Dataset version model
- [ ] Immutable version rules
- [ ] Provenance declaration model
- [ ] API and validation tests

## Milestone 3 — Secure intake
- [ ] Upload policy and size limits
- [ ] Private quarantine storage
- [ ] Content-based format detection
- [ ] SHA-256 fingerprints
- [ ] Duplicate detection
- [ ] Malware scanning interface
- [ ] Archive and parser resource protections

## Milestone 4 — Evidence and audit
- [ ] Evidence records and protected references
- [ ] Integrity metadata
- [ ] Visibility/access controls
- [ ] Append-oriented audit events

## Milestone 5 — Rights & Policy Enforcement Engine
- [ ] Purpose/action-scoped grants
- [ ] Centralized policy decision interface
- [ ] Default-deny behavior
- [ ] Approval/revocation lifecycle
- [ ] Decision audit records

## Milestone 6 — Common Inspection Engine
- [ ] Coordinator and run lifecycle
- [ ] Inspector contract and capability declarations
- [ ] Structured-data inspector
- [ ] Findings and evidence locators
- [ ] Human review workflow

## Milestone 7 — Agent governance
- [ ] Task contracts
- [ ] Tool allow-list
- [ ] Scoped execution and limits
- [ ] Policy check on every tool action
- [ ] Prompt-injection resistant content handling

## Milestone 8 — Trust Passport and provenance graph
- [ ] Claim/evidence relationships
- [ ] Version-aware lineage
- [ ] Passport snapshots and disclosure controls
- [ ] Historical/current trust states

## Milestone 9 — Controlled data exchange
- [ ] Discovery/catalogue
- [ ] Rights-aware listing
- [ ] Request/approval/access fulfillment
- [ ] Licensing records

## Delivery rule

Each milestone must include implementation, automated tests, review of security implications, and verified behavior before it is marked complete.
