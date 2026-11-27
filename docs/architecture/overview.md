# SDIX Architecture Overview

## Mission

Provide a secure, auditable environment for organisations to register, version, inspect, govern, understand, and exchange datasets under explicit rights and policies.

## Architectural layers

1. **Identity and organisation boundary** — authentication, organisations, memberships, roles, and tenant isolation.
2. **Dataset registry** — dataset identity, metadata, contributors, immutable versions, and lineage.
3. **Secure intake** — upload limits, quarantine, file-type validation, malware scanning integration, and storage abstraction.
4. **Evidence registry** — evidence records, integrity hashes, visibility rules, verification state, and audit history.
5. **Rights and policy enforcement** — purpose/action-specific grants and centralized decisions.
6. **Inspection framework** — common orchestration contract with modality-specific inspectors.
7. **Dataset readiness assessment** — purpose- and version-specific evaluation combining scan state, inspection findings, provenance evidence, and policy simulation without blanket approval.
8. **Agent governance** — scoped task execution through approved tools and policy checks.
9. **Trust Passport** — evidence-backed claims, provenance, quality/security summaries, rights, limitations, and history.
10. **Data exchange** — controlled discovery, licensing, and access fulfillment.

## Trust boundaries

- Browser/client: untrusted.
- Uploaded content: untrusted and potentially malicious.
- AI-generated output: untrusted until validated; it cannot grant rights or mark claims verified.
- Worker processes: isolated, resource-limited, and denied network access by default where feasible.
- Storage: private by default; access through authorization-controlled services.
- Tenant: every query and object access must be scoped to an authorized tenant.

## Data integrity

Dataset originals and published versions must not be silently overwritten. Corrections and transformations produce new version records with lineage. Hashes support byte-integrity checks but do not prove provenance, authenticity, legal rights, or scientific validity.

## Implementation approach

Build a modular Django monolith first. Keep domain boundaries explicit and introduce services/workers only when measurable needs justify them. Avoid premature microservices and graph databases.


## Policy enforcement
A central Rights & Policy Enforcement Engine will decide access by subject, resource/version, action, purpose, and context. Tenant membership alone will not authorize high-impact use such as model training, redistribution, or publication. Policy defaults to deny, and grant lifecycle/evidence will be recorded separately from the decision result. AI agents cannot issue or approve rights grants.
