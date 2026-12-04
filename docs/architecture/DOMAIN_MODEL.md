# SDIX Domain Model

**Status:** Phase 0 mapping of implemented Django models and target domains. This document records ownership boundaries; it does not authorize a schema rewrite.

## Current ownership map

| Domain/application | Implemented records | Primary relationship and responsibility |
|---|---|---|
| `organizations` | `Organization`, `Membership` | Membership joins Django users to an organization with owner/admin/member/auditor role and active state. Organization is the owner of datasets and research projects. |
| `authn` | `APIKey` | Organization-bound developer credential with hashed secret, lifecycle, expiry and scopes; authentication identity is a user plus key context. |
| `datasets` | `Dataset`, `DatasetVersion` | Dataset belongs to an organization; versions are numbered, append-only records with checksum, schema and provenance declaration. |
| `projects` | `ResearchProject`, `ProjectDataset` | Project belongs to an organization; link pins an immutable dataset version and is retained. Project visibility is not presently modeled. |
| `intake` | `Artifact`, `ArtifactScanOutboxEvent` | Uploaded artifact belongs to a dataset version; quarantine/scan lifecycle is dispatched with durable outbox state. |
| `inspection` | `InspectionRun`, `Finding`, `FindingReview`, `InspectionOutboxEvent` | Run binds an organization, version and clean artifact; findings are retained and reviews are append-oriented. |
| `evidence` | `Claim`, `EvidenceItem`, `ClaimEvidenceLink`, `ClaimAssessment` | Claims and supporting/contradicting/context evidence are scoped to organization and dataset/version; assessments capture human review. |
| `policy` | `AccessGrant`, `GrantEvent`, `PolicyDecision`, `PolicyChangeSimulation` | Grants describe subject/resource/action/purpose; lifecycle events, execution-time decisions and non-authorizing simulations are distinct records. |
| `readiness` | `ReadinessAssessment` | Immutable purpose/version assessment snapshot references source evidence and a policy preview; it is not an authorization grant. |
| `passport` | `PassportSnapshot` | Versioned organization-visible summary snapshot with canonical digest; public disclosure is not implemented. |
| `audit` | `AuditEvent` | Organization-scoped append-oriented activity record. This does not yet explain decision rationale as a Decision Ledger would. |
| `lineage` | `LineageEvent`, `LineageDatasetNode`, `LineageEventDataset`, `LineageMappingHistory` | Captures external OpenLineage runs/dataset observations and explicit organization-owned mapping history. |
| `research_activity` | `ResearchActivity`, `ReproducibilitySnapshot` | Project activity and immutable, checksummed project manifest for reproducibility. |
| `research_execution` | `ExecutionEnvironment`, `ResearchExecution`, `ExecutionAttempt`, `ExecutionEvent` | Organization-scoped environment and project execution metadata pinned to snapshot/environment digests; queue currently records intent without dispatch. |
| `transformations` | `TransformationProposal`, `TransformationApproval`, `TransformationExecution`, `TransformationVerification`, `TransformationOutboxEvent` | Proposal binds exact source version, inspection, findings and evidence; independent owner/admin approval and policy decision precede execution; output is a new immutable version with a quarantined artifact, lineage, scan, inspection, reassessment and Passport verification. Current operation is bounded CSV exact-duplicate removal. |

## Relationship sketch

```mermaid
erDiagram
  ORGANIZATION ||--o{ MEMBERSHIP : has
  ORGANIZATION ||--o{ DATASET : owns
  DATASET ||--o{ DATASET_VERSION : versions
  DATASET_VERSION ||--o{ ARTIFACT : receives
  DATASET_VERSION ||--o{ INSPECTION_RUN : inspected_as
  INSPECTION_RUN ||--o{ FINDING : produces
  DATASET_VERSION ||--o{ TRANSFORMATION_PROPOSAL : source_for
  TRANSFORMATION_PROPOSAL ||--o| TRANSFORMATION_APPROVAL : reviewed_by
  TRANSFORMATION_PROPOSAL ||--o| TRANSFORMATION_EXECUTION : executed_as
  TRANSFORMATION_EXECUTION ||--o| TRANSFORMATION_VERIFICATION : verified_by
  TRANSFORMATION_EXECUTION }o--|| DATASET_VERSION : creates
  DATASET_VERSION ||--o{ CLAIM : described_by
  CLAIM ||--o{ CLAIM_EVIDENCE_LINK : supported_by
  ORGANIZATION ||--o{ RESEARCH_PROJECT : owns
  RESEARCH_PROJECT ||--o{ PROJECT_DATASET : references
  DATASET_VERSION ||--o{ PROJECT_DATASET : pinned_in
  RESEARCH_PROJECT ||--o{ REPRODUCIBILITY_SNAPSHOT : snapshots
  REPRODUCIBILITY_SNAPSHOT ||--o{ RESEARCH_EXECUTION : pins
  RESEARCH_EXECUTION ||--o{ EXECUTION_ATTEMPT : attempts
```

The diagram omits several supporting joins and records for readability. Enforce organization consistency in services and database constraints where practical; model-level validation alone can be bypassed by bulk operations.

## Canonical future concepts

Add these only when a coherent workflow is ready, reusing current records:

- **Database connection:** organization-owned connector metadata referencing encrypted credentials; connector type and policy, validation state, schema observation and operation audit. Secret material must not be exposed by API serializers.
- **Data change set / DCR:** proposed changes bind to a base version or external schema revision, include bounded diff and evidence, require reviews, and integrate only after current policy and conflict checks.
- **Further transformation work:** extend the implemented CSV duplicate-removal workflow with reviewed operations/formats, evaluation, and production-grade isolation/storage. Preserve its immutable inputs, independent approval, policy recheck, output version, validation and lineage; never mutate source artifacts.
- **Decision Ledger entry:** actor/system, type, outcome, policy version, evidence references, alternatives/approval where recorded, model/algorithm version, expected impact and verification outcome. Link to existing audit, policy, finding, transformation, execution and passport IDs.
- **AI execution:** shared task, agent/model/tool versions, policy decision, budget, approval, bounded input/output references, evidence and evaluation. It is absent from the data model today.
- **Statistical programme/contribution:** explicit purpose/legal basis, target population, methodology, indicators, contributor agreement, permitted computation and retention; raw contributions remain contributor-scoped.

## Invariants to preserve

1. Every organization-owned resource resolves to an organization through a validated relationship.
2. Cross-domain references carry exact immutable version IDs where data may change.
3. Source artifacts and version records are retained; corrections create new lineage-linked outputs.
4. A readiness or passport record summarizes evidence; neither grants access.
5. A project membership/visibility policy must not implicitly grant access to linked dataset bytes.
6. External database credentials are never stored in ordinary model JSON, logs, or execution manifests.
7. Execution attempts and decisions are append-only evidence; retries create new records.
