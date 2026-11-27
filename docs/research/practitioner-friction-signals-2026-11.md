# Practitioner Friction Signals — SDIX Product Discovery

**Research date:** 27 November 2026  
**Source type:** Public practitioner discussions, primarily Reddit.  
**Interpretation:** Anecdotal and self-selected. These reports are discovery signals, not representative measurements of vendor-wide product quality.

## 1. Governance adoption depends on people and operating processes

Collibra discussions describe long or overwhelming implementations, questions about day-to-day value, and catalogues that are underused when business ownership and data-governance practices are weak. One experienced practitioner describes the value as concentrated in a relatively small subset of data and warns about the long tail of defining ownership, contracts, lineage, quality, SLAs, and reusable data objects.

**SDIX response**
- Guide an organisation to a useful first dataset record rather than requiring an enterprise taxonomy up front.
- Make dataset ownership and stewardship explicit.
- Turn missing metadata into manageable tasks: source, owner, collection method, update cadence, licence evidence, and limitations.
- Add due dates and review reminders for declarations that can become stale.
- Measure successful use of data records and completed tasks, not just catalogue size.
- Keep business value visible: show which assessment or permission decision the metadata unblocks.

These reports suggest that SDIX must support an operating model, not assume that software alone creates governance.

## 2. Policy and platform changes need preflight checks

A recent Unity Catalog migration discussion reports old table identifiers no longer resolving, some jobs failing under a new cluster access mode, and permissions needing to be granted again. Other participants recommend testing representative jobs and scanning notebooks or SQL before moving everything.

**SDIX response**
- Preview the effect of a grant or policy change before applying it.
- Add a policy-diff report comparing current and proposed access.
- In future connector migrations, identify affected datasets, principals, jobs, and permissions before rollout.
- Support staged rollout, approvals, rollback plans, and post-change verification.
- Do not infer that an access migration is safe merely because a schema migration completed.

The current SDIX policy dry-run is a first step: it previews one subject/action/purpose/version combination. A future policy-change simulator should compare complete policy states.

## 3. Lineage coverage can be partial across heterogeneous pipelines

A Databricks practitioner describes expecting Microsoft Purview to provide a unified lineage view over a complex environment with batch and streaming, Unity Catalog, Spark pipelines, dbt, notebooks, scheduled jobs, and ad-hoc SQL. The reported coverage did not meet that expectation.

**SDIX response**
- Ingest OpenLineage events where available.
- Preserve event identity, producer, timestamp, and source.
- Distinguish declared, observed, inferred, and unknown lineage relationships.
- Display coverage limitations for notebook, streaming, manual, and unsupported processes.
- Never treat a missing lineage event as proof that no transformation occurred.

The product must expose lineage confidence and coverage instead of displaying an apparently complete graph without evidence.

## 4. ML teams need integration, not another closed all-in-one stack

An MLOps discussion describes stitching together experiment tracking, data versioning, orchestration, model hosting, and training infrastructure. Replies disagree about the need for a single platform, but several emphasise that tools should compose cleanly and preserve context across stages.

**SDIX response**
- Provide versioned APIs and documented integration contracts.
- Link a dataset version to external training/evaluation run IDs and model artifacts where the source system supplies them.
- Preserve preprocessing, dependency, and lineage references as evidence.
- Keep SDIX focused on dataset evidence, rights, and readiness—not on replacing MLflow, DVC, Kubeflow, Airflow, or cloud compute.
- Use standards and adapters so a customer can keep its existing stack.

This is a strong strategic reason to build SDIX as a neutral trust/control layer rather than a monolithic MLOps platform.

## 5. Teams want a coherent operational picture

A Databricks Governance Hub discussion describes governance information being scattered across catalogue views, system tables, admin/cost pages, and tags. The proposed account-level hub is valued by some commenters because it offers a consolidated view of governance posture, AI spend, tags, and auditability; another commenter notes that access-control options still matter.

A separate Fabric/Databricks discussion describes practical friction when sharing data between ecosystems, while other practitioners describe workable coexistence patterns.

**SDIX response**
- Provide one organisation-level view of dataset readiness, evidence gaps, restrictions, access decisions, and review workload.
- Support role-limited read-only reporting.
- Keep data and evidence exportable through versioned APIs.
- Build connectors around stable contracts rather than coupling SDIX to one cloud vendor.
- Treat interoperability as a core requirement, not a later marketing feature.

## 6. Product decisions

| Practitioner friction | SDIX capability | Status |
|---|---|---|
| Governance adoption and missing stewardship | Guided intake, ownership and review tasks | Planned |
| Policy troubleshooting | Explainable decisions and dry-run simulation | Implemented and verified by GitHub Actions (52 tests passed) |
| Risky permission changes | Policy diff and preflight simulation | Future extension |
| Partial lineage | OpenLineage adapter and coverage labels | Planned |
| Fragmented ML toolchain | Versioned integrations and external run references | Planned |
| Scattered governance reporting | Organisation-level operational view | Planned |
| Cross-platform interoperability | Provider-neutral connector contracts | Planned |

## 7. Practitioner discussion links

- Collibra implementation and governance experience: https://www.reddit.com/r/dataengineering/comments/1fz831e/what_is_your_experience_with_collibra/
- Collibra implementation effort and business value: https://www.reddit.com/r/data/comments/1x61es8/collibra_does_it_haver_payoff_or_is_it_an_endless/
- Unity Catalog migration issues and preflight lessons: https://www.reddit.com/r/databricks/comments/1xgwi9l/what_broke_when_we_move_to_unity_catalog/
- Purview and Databricks lineage expectations: https://www.reddit.com/r/databricks/comments/1r106b5/we_expected_purview_to_be_our_databricks_data/
- Databricks Governance Hub and consolidated visibility: https://www.reddit.com/r/databricks/comments/1w46d5q/databricks_governance_hub_beta/
- ML pipeline toolchain fragmentation and interoperability: https://www.reddit.com/r/MLOps/comments/1na6osk/why_is_building_ml_pipelines_still_so_painful_in/
- Fabric and Databricks coexistence/interoperability: https://www.reddit.com/r/MicrosoftFabric/comments/1l1rxk7/has_anyone_successfully_implemented_a_fabric/

**Caution:** Individual threads can be deleted, edited, or reflect unusual deployments. Their value is in identifying questions for customer interviews and product experiments—not proving that every customer of a vendor has the same problem.
