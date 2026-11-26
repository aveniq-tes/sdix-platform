# Evidence, Claims, and Verification — Architecture v0.1

## Purpose
Represent what a dataset contributor asserts, what evidence is supplied, what relationships exist between claims and evidence, and what an authorized reviewer concludes. Evidence is not automatically proof; provenance, hash integrity, legal rights, and scientific validity are separate questions.

## Domain records

### Claim
An immutable assertion scoped to a dataset or a specific dataset version. Claim categories include source/origin, collection method, collection timeframe, environment, rights/licence, consent, transformations, quality, representativeness, and limitations. Claim text is attributed to its declarant and remains a declaration until assessed.

### Evidence item
An immutable reference or structured record such as a contributor declaration, protocol description, external reference, agreement reference, collection log, inspection result, or human note. Uploaded files are not embedded here; evidence attachments must go through private intake and later authorized linking. External URLs are stored, not fetched, so this service does not introduce SSRF.

### Claim-evidence relationship
An immutable relation: supports, contradicts, or contextualizes. Multiple pieces of evidence may relate to one claim; evidence may support or contradict multiple claims.

### Assessment
An append-only review result that changes the claim's current assessed state without editing the claim. Statuses: submitted, corroborated, verified, disputed, rejected, expired, superseded. Assessment includes method, rationale, optional confidence, reviewer, timestamp, and scope.

## Verification rules
- Contributor declarations are never self-verified.
- AI or automated assessment may flag, corroborate, or dispute but cannot mark a claim verified.
- Verified requires an authorized human reviewer and recorded basis.
- Reviewer should not be the original declarant for the claim being verified.
- Verification is scoped to the specific claim, dataset/version, evidence set, method, and review date.
- New or contradictory evidence does not erase earlier assessment; it creates a new assessment and may change the current state.
- A verified claim does not imply the dataset is globally trusted, lawful for every use, or scientifically sound.

## Visibility
Evidence is organization-restricted by default. Public disclosure must be explicit and must not reveal private source files, personal information, confidential agreements, or protected metadata. Disclosure policy will be enforced centrally as the Rights & Policy Engine develops.

## API plan
- List/create claims within an organization.
- List claims scoped to a dataset or version.
- Add evidence and relationship to a claim.
- Read claim history and assessment history.
- Create assessments through a review endpoint restricted to reviewer roles.

## Integrity and audit
Claims, evidence items, links, and assessments are append-oriented. Each create/review action writes an audit event. Database-level tamper-evidence and signed Passport snapshots are future work.

## Out of scope
This first implementation does not adjudicate legal rights, fetch external sites, validate document authenticity, or create a single numeric trust score. It provides traceable records and review workflows only.


## Implementation status
Claim, EvidenceItem, ClaimEvidenceLink, and ClaimAssessment models and tenant-scoped API endpoints are implemented in the repository. Claims and evidence are immutable, assessment history is append-only, and verification is restricted to authorized human reviewers who are not the claim declarant. External evidence URLs are stored as HTTPS references only and are never fetched. Tests are authored but not executed. File attachments, disclosure controls, and legal/right adjudication remain out of scope for this iteration.
