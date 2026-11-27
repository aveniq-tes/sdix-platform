# Dataset Readiness Assessment — Architecture Proposal v0.1

**Status:** Implemented v0.1; GitHub Actions verified on 27 November 2026 (68 tests passed).
**Date:** 27 November 2026

## 1. Purpose

A dataset can be readable and still be unsuitable or unauthorized for a particular use. SDIX should produce a version-bound, purpose-specific assessment for a declared intended use and named subject.

The assessment is an evidence summary and workflow aid. It is not legal advice, a certification, a guarantee of scientific validity, or a grant of permission. A real protected operation must independently enforce authorization at execution time.

## 2. Inputs

An assessment identifies the organisation, dataset version, intended subject, registered purpose and mapped action, short intended-use description, and relevant context such as target population, geography, time period, sampling approach, and known limitations. Context is declared by the requester and must not be presented as verified fact.

## 3. Evidence sources

Compose existing SDIX records rather than duplicating them:
- Secure intake: artifact state, scanner result/version, format, size, and SHA-256.
- Inspection: completed run for the exact artifact/version and immutable findings.
- Claims: dataset- and version-scoped origin, collection, rights, representativeness, and limitation claims.
- Evidence: supporting/contradicting links and evidence identifiers, not raw file contents.
- Rights & Policy: dry-run authorization preview for subject, action, purpose, and exact version.
- Context: intended-use information explicitly marked as declared.

Preserve source record IDs and versions so a reviewer can reproduce why the outcome was produced.

## 4. Initial purpose profiles

| Purpose | Action | Evidence emphasis |
|---|---|---|
| internal_quality_review | dataset.read | Origin, collection context, internal review scope |
| research_analysis | dataset.read | Origin, collection, rights, stated limitations |
| model_training | model.train | Origin, collection, rights, representativeness, limitations |
| model_evaluation | model.evaluate | Origin, collection, rights, evaluation population, limitations |
| commercial_service | model.inference | Origin, collection, rights, privacy review |
| publication | dataset.publish | Origin, rights, attribution, disclosure limitations |
| redistribution | dataset.redistribute | Origin, redistribution rights, disclosure limitations |

These are product profiles, not claims that the same evidence is required by law for every use. Validate profiles with customers and domain experts before turning them into hard controls.

## 5. Outcome vocabulary

- eligible: available checks passed for this defined purpose, version, and subject; this does not replace execution-time policy enforcement.
- eligible_with_conditions: usable only subject to recorded non-blocking caveats or remediation.
- requires_human_review: disputed claims, high-severity findings, privacy signals, or material uncertainty need an authorised reviewer.
- blocked: policy preview denies the requested action, a scanner rejects the artifact, or a critical blocker exists.
- insufficient_evidence: required inspection, evidence, context, or provenance is absent.

No universal trust score and no undifferentiated APPROVED/REJECTED state. Every output shows checks, statuses, source references, method, limitations, and rationale. Not assessed must never silently become passed.

## 6. Deterministic rules before AI

- Require a scanner-clean artifact for inspection-dependent use.
- Require a completed inspection of the exact artifact tied to the requested version.
- Treat critical findings as blockers and high-severity findings as human-review triggers.
- Treat personal-data pattern findings as privacy-review signals; do not infer a legal basis or automatically demand consent where another lawful basis may apply.
- Require purpose-profile-specific claims and supporting evidence.
- Treat disputed, rejected, expired, or superseded claims as unresolved.
- Call the centralized policy simulator for the intended subject/action/purpose/version.
- Never use an assessment as a substitute for real-time authorization.

## 7. Snapshot and reproducibility

An immutable assessment snapshot contains dataset/version identity, content hash, intended subject, action, purpose, declared context, profile/engine versions, artifact/scan/inspection/finding identifiers, claim/assessment/evidence identifiers, policy preview and policy version, outcome, check-by-check reasons, creator, and timestamp.

Store a canonical JSON SHA-256 digest. A new assessment is created when source records, policy, profile, or intended-use context changes. Hashing proves snapshot integrity, not truth of source claims.

## 8. Implemented API

- `POST /api/v1/datasets/{dataset_id}/versions/{version_id}/readiness-assessments/`
- `GET /api/v1/datasets/{dataset_id}/versions/{version_id}/readiness-assessments/`
- `GET /api/v1/readiness-assessments/{assessment_id}/`

Request JSON example:

```json
{
  "purpose": "model_training",
  "declared_context": {
    "geography": "Ghana",
    "population": "Declared target population",
    "time_period": "2025-2026",
    "limitations": "Known sampling limitations"
  }
}
```

Allowed context keys: description, geography, time_period, population, sampling_method, limitations, model_family, business_context. Values are strings, up to 500 characters. Context is declarative, not verified.

API-key scopes: `readiness.create` and `readiness.read`.

## 8. API concept

- POST /api/v1/datasets/{dataset_id}/versions/{version_id}/readiness-assessments/
- GET /api/v1/datasets/{dataset_id}/versions/{version_id}/readiness-assessments/
- GET /api/v1/readiness-assessments/{assessment_id}/

Enforce tenant membership and dedicated API-key scopes. A member can assess for themselves; assessing another subject requires owner/admin authority. Never expose grant basis text, secrets, raw personal data, or evidence file contents.

## 9. Security and failure behaviour

- Default deny on rights; the policy service remains authoritative.
- Assessment generation is read-only with respect to grants and source evidence.
- No grant is created or approved as a side effect.
- No external URL is fetched during assessment.
- Bound query sizes, apply deterministic ordering, and limit finding records in snapshots.
- Failed inspection, unavailable scanner, or unavailable policy service must produce blocked or insufficient-evidence outcomes, never eligible.
- Audit creation with actor, tenant, dataset version, outcome, and correlation ID, without raw data.

## 10. Required validation

Test missing/quarantined/rejected scans; missing/failed/wrong-version inspections; missing or contradictory claims; claims without supporting evidence; submitted/disputed/verified/corroborated claims; denied/wrong-purpose/wrong-version/expired/revoked grants; critical/high/medium findings; privacy signals; cross-tenant access; immutability; digest validation; and new snapshots after source changes.

## 11. Implementation sequence

1. Model, migration, versioned profile registry, deterministic service.
2. Tenant-scoped API and strict input validation.
3. Tests for all outcome branches and tenant boundaries.
4. Add assessment summaries to Trust Passport after schema stabilisation.
5. Add human-review tasks and role-aware reporting.
6. Introduce AI explanations only as a separate untrusted interpretation layer grounded in check IDs and evidence references.

Do not add an AI-generated trust score. Keep deterministic readiness facts separate from narrative explanation.
