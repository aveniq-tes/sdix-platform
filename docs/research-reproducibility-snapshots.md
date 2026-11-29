# Research reproducibility snapshots

SDIX can create a frozen record of the research state for a project.

## Create a snapshot
`POST /api/v1/projects/{project_id}/snapshots/`

The endpoint captures:
- Project identity, research question, objectives and status.
- Exact dataset versions pinned to the project, including checksums, schema and provenance declarations.
- Research activities, including their authorship, timestamps and correction links.
- Completed inspection runs and their findings.
- Evidence items and claims associated with the pinned dataset versions, including claim assessments.
- OpenLineage observations mapped to the exact pinned dataset versions.

The response includes a SHA-256 digest of the canonical JSON manifest.

## List and retrieve snapshots
- `GET /api/v1/projects/{project_id}/snapshots/`
- `GET /api/v1/projects/{project_id}/snapshots/{snapshot_id}/`

Snapshots are append-only. Creating a later snapshot does not change an earlier one. A snapshot records the state SDIX could see when it was created; it does not guarantee that external sources remain available or that a third-party computation can be rerun.

## Permissions
The API follows project membership and the existing `projects.read` / `projects.write` API-key scopes. Auditors can read but cannot create snapshots. Snapshot creation is recorded in the organisation audit log.

## Important limits
The manifest stores metadata and references, not copies of every raw dataset file. Dataset bytes are represented by their immutable version identifiers and available SHA-256 checksums. A dataset version without a checksum cannot be independently verified from the manifest alone. The digest detects manifest changes; it is not a digital signature and does not prove who created the snapshot outside SDIX.
