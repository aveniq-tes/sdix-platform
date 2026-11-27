# Trust Passport — Design v0.2

## Purpose
Provide a version-bound, evidence-linked summary of what SDIX has recorded and inspected about a dataset. The Passport is a snapshot, not a universal trust score, legal certification, or quality guarantee.

## Snapshot contents
- Dataset and immutable version identifiers, checksum, size, format.
- Contributor declarations and provenance claims, with current assessment state and claim scope.
- Evidence references and relationship (supports/contradicts/context); disclosure level applies.
- Intake/security state and scanner name/version/outcome; scanner-clean is not a guarantee.
- Inspection run summary, findings by severity/category, and review state.
- Rights grants summarized by action, purpose, scope, and lifecycle; do not disclose grantee identity or confidential agreement content.
- Purpose-specific readiness assessment history (outcome, assessment engine/profile versions, checksum, snapshot and subject reference).
- Mapped OpenLineage external dataset nodes and bounded recent event/run observations; organisation-level unmapped nodes are surfaced as context.
- Transformation/lineage and audit event references when available.
- Known limitations, missing evidence, unresolved disputes, and review timestamps.

## Snapshot rules
- Snapshots are immutable and versioned per dataset version.
- New material evidence, inspection, assessment, grant, or lineage changes require a new snapshot.
- Store canonical JSON and a SHA-256 digest for integrity verification.
- Hash proves snapshot byte/content integrity, not truth of its statements.
- No numeric composite trust score in the MVP. Present dimensions and limitations separately.

## Visibility
Initial visibility is organisation-restricted only. Public or marketplace disclosure requires a separate explicit disclosure workflow, rights check, redaction review, and approval. A public Passport must never expose personal data, raw evidence, private source URLs, confidential licences, or sensitive findings.

## API plan
- Generate a snapshot for a dataset version.
- List snapshots for a version.
- Retrieve a snapshot and verify its hash.
- Future: approved public redacted snapshot and signed export.


## Implementation status
The Passport snapshot service/API is implemented. Snapshots are organisation-restricted, immutable, revisioned per dataset version, and integrity-checked using canonical JSON SHA-256. They include version metadata, intake/scanner state, inspection summaries and findings, claims/evidence links, rights grant state, purpose-specific readiness assessment snapshots, mapped lineage observations and bounded unmapped lineage context, recent audit history, and explicit limitations. CI tests verify snapshot content and checksum. No public disclosure or composite score is enabled.
