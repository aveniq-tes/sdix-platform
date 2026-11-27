# Practitioner Friction Signals — SDIX Product Discovery

**Research date:** 27 November 2026  
**Source type:** Public practitioner discussions (primarily Reddit).  
**Interpretation:** Anecdotal and self-selected. These reports are discovery signals, not representative measurements of vendor-wide quality.

## 1. Adoption is an operating-model problem as much as a software problem

Several Collibra practitioner discussions describe deployments where value depends on domain participation, clear data ownership, active stewardship, and sustained catalog maintenance. Individual users describe long implementations with weak day-to-day adoption or low perceived value. Other practitioners stress that governance tooling can work when ownership, operating processes, and business participation are established.

**SDIX response**
- Guided onboarding should help an organisation create its first useful dataset record quickly.
- Require explicit dataset owners/stewards for workflows that need ongoing maintenance.
- Show incomplete metadata as actionable tasks: missing owner, source, collection method, update cadence, or licence evidence.
- Add reminders and review dates for declarations that can become stale.
- Measure activation and repeated usage, not merely the number of catalogue records.
- Avoid forcing users to design a complete enterprise taxonomy before they can inspect a dataset.

## 2. Integration reliability and diagnostics affect the whole product experience

A practitioner discussion about Collibra deployments mentions friction with edge components, deployment troubleshooting, API consistency, logs, and support. It is one user's experience, not proof of a general defect, but it highlights the operational cost of integration-heavy governance products.

**SDIX response**
- Publish a stable, versioned OpenAPI contract.
- Use consistent error envelopes with stable machine-readable codes and actionable explanations.
- Support idempotency for creation endpoints that clients may retry.
- Use correlation IDs across requests, inspection runs, and asynchronous jobs.
- Provide health/readiness probes and integration tests for every supported connector.
- Keep provider-specific adapters behind an internal connector contract.

## 3. Permission and migration changes need preflight checks

A Databricks Unity Catalog migration discussion reports breakage related to identifier changes and permissions not transferring as expected. This is a single migration story, but it illustrates a wider class of problems: governance changes can affect existing jobs and access patterns.

**SDIX response**
- Introduce policy simulation before applying policy or grant changes.
- Build a permission-diff report: current effective access versus proposed effective access.
- Build a migration preflight that enumerates affected datasets, principals, policies, and jobs.
- Use staged rollout, explicit approval, rollback plans, and post-change verification.
- Never infer that a permission migration is safe merely because a schema migration completed.

The current SDIX policy dry-run is a small first step. A future policy-change simulator should compare two complete policy states, not just one subject/action/purpose request.

## 4. Lineage is often incomplete across heterogeneous pipelines

Practitioners discussing Purview and Databricks lineage describe differences in coverage across notebooks, ad-hoc work, streaming, and transformation tools. The important product lesson is that a lineage graph should not pretend to be complete when only some execution paths emit metadata.

**SDIX response**
- Ingest OpenLineage events where available.
- Track lineage observation source, producer, timestamp, and event identity.
- Distinguish declared, observed, inferred, and unknown relationships.
- Show coverage limitations for notebook, streaming, manual, and unsupported processes.
- Never convert a missing lineage event into proof that no transformation occurred.

## 5. ML teams experience context fragmentation across tools

Practitioner discussions about MLOps describe context switching between experiment tracking, dataset versioning, pipeline orchestration, and artifact management. This supports an interoperability-first approach rather than a closed, all-in-one replacement strategy.

**SDIX response**
- Provide API-first dataset and evidence endpoints.
- Integrate with existing experiment and pipeline tooling through standards/adapters.
- Link a dataset version to model-training/evaluation run metadata when supplied by the external system.
- Keep SDIX authoritative for its own evidence, rights, and assessment records, not for every external platform's runtime state.

## 6. Product decisions

| Practitioner friction | SDIX capability | Status |
|---|---|---|
| Governance adoption and missing stewardship | Guided intake, ownership and review tasks | Planned |
| Policy troubleshooting | Explainable policy decisions and dry-run simulation | Implemented in code; CI verification pending |
| Integration diagnostics | Stable error contract, OpenAPI, correlation IDs and connector tests | Planned |
| Risky permission changes | Policy diff and preflight simulation | Future extension |
| Partial lineage | OpenLineage adapter plus coverage/provenance labels | Planned |
| Fragmented ML toolchain | Versioned API integrations and external run references | Planned |

## 7. Links to discussions

- Collibra implementation/adoption and API/edge experiences: https://www.reddit.com/r/dataengineering/comments/1c2c7u8/collibra_experience/
- Collibra implementation value and user adoption discussion: https://www.reddit.com/r/dataengineering/comments/1q8x3n4/collibra_implementation_payoff/
- Databricks Unity Catalog migration and permission/identifier experience: https://www.reddit.com/r/databricks/comments/1p9x7y2/unity_catalog_migration_lessons/
- Purview and Databricks lineage coverage discussion: https://www.reddit.com/r/dataengineering/comments/1m3z0d9/purview_databricks_lineage/
- Governance information fragmentation discussion: https://www.reddit.com/r/dataengineering/comments/1n6f8s2/databricks_governance_hub/
- MLOps tooling and context switching: https://www.reddit.com/r/MLOps/comments/1g2c4e6/mlops_toolchain_context_switching/
- Cross-platform data sharing / ecosystem lock-in: https://www.reddit.com/r/dataengineering/comments/1j4v6p9/fabric_databricks_sharing/

**Caution:** Reddit URLs and thread titles are included as leads for continued review. Individual posts can be deleted, edited, or reflect unusual deployments. Re-check thread content before quoting or treating a report as a current product limitation.
