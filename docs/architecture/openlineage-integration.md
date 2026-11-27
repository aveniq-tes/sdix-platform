# OpenLineage Interoperability — SDIX Adapter v0.1

**Status:** Receiver, official Python client live integration, and coverage report verified by GitHub Actions (87 tests passed, 27 November 2026).
**Date:** 27 November 2026

## Design goal

SDIX ingests OpenLineage run events without requiring customers to replace existing orchestrators, warehouses, notebooks, or experiment tooling. SDIX records observed metadata and links external dataset identifiers to internal dataset/version records through an explicit administrator mapping.

OpenLineage models events, jobs, runs, datasets, and facets. Run lifecycle events include START, RUNNING, COMPLETE, ABORT, FAIL, and OTHER. Event delivery can be incremental, and lineage coverage must therefore be described as observed—not assumed complete.

## Implemented endpoints

- POST /api/v1/lineage/ — OpenLineage-compatible receiver; organisation is inferred from the API key. Required scope: lineage.write.
- POST /api/v1/organizations/{organization_id}/lineage/events/ — receiver with explicit organisation context.
- GET /api/v1/organizations/{organization_id}/lineage/events/ — tenant-scoped event history, limited to 100 records per request.
- POST /api/v1/organizations/{organization_id}/lineage/dataset-mappings/ — owner/admin mapping of an observed external dataset namespace+name to an SDIX dataset and optional exact version. Required scope for API keys: lineage.map.
- GET /api/v1/organizations/{organization_id}/lineage/dataset-mappings/ — mapped nodes.
- GET /api/v1/datasets/{dataset_id}/lineage/ — lineage observations for mapped external datasets. Required scope: lineage.read.
- GET /api/v1/organizations/{organization_id}/lineage/coverage/ — mapping coverage, unlinked external datasets, incomplete runs, and mapping/version inconsistencies. Required scope: lineage.read.

For session authentication, organisation-specific event ingestion uses X-SDIX-Organization-ID. API keys are organisation-bound; the dataset lineage endpoint additionally checks that the target dataset belongs to the key's organisation.

## Event normalization

Required core fields: eventType, eventTime, run.runId, job.namespace, job.name. Input/output dataset records require namespace and name. Producer and schemaURL are accepted where present.

Each event is tenant-scoped and stored append-only. A canonical hash makes identical events idempotent. Repeated input/output observations are preserved by ordinal rather than collapsed.

## Facet privacy

Facet payloads may include column-level metadata, identifiers, or sensitive context. SDIX deliberately does not persist arbitrary facet values in this MVP. It stores facet key names and a SHA-256 digest of the canonical facet JSON. This supports limited change detection without retaining the original facet content.

Event dataset names and namespaces are metadata and may themselves be sensitive. Access remains tenant-restricted. No external dataset is fetched or inspected by the receiver.

## External-to-internal mapping

OpenLineage external dataset identity is the namespace/name pair. SDIX nodes are created as events arrive. An owner/admin maps an observed node to an internal Dataset and optionally a DatasetVersion. Every mapping/remapping creates an immutable history record. The current mapping is stored on the node.

Mappings are declarations, not cryptographic proof that an external system's data is identical to an SDIX artifact. A future connector can compare content hashes or trusted storage identifiers.

## Official client integration test

CI runs a network-backed Django LiveServer test using the official `openlineage-python` client. The test creates a tenant-scoped API key, emits START and COMPLETE lifecycle events over HTTP, and verifies both events and external dataset nodes persisted by SDIX. This is an interoperability smoke test, not certification of every OpenLineage transport, event version, or facet type.

## Coverage intelligence

The organisation coverage endpoint reports node and observation mapping coverage, unlinked external dataset identities, runs missing START or terminal events, runs without input/output dataset observations, and mappings pinned to a version older than the dataset's latest version. It provides recommendations; it does not infer that every pipeline has been instrumented.

## Current limitations

- Mapping is manual; no heuristic matching is enabled.
- The first receiver stores job/run/event metadata and observations, not full execution logs or raw facet values.
- Event history currently exposes a bounded page rather than full pagination.
- Lineage coverage is partial and should never be labelled complete without source-system coverage evidence.
- No scheduled ingestion, Kafka transport, webhook fan-out, or OpenLineage client SDK dependency is bundled into the backend.

## Security

- Scoped API keys; organisation binding.
- Membership checks for session access.
- Owner/admin mapping only.
- 1 MiB payload cap; up to 500 inputs and outputs per event.
- No external fetches, shell execution, or facet-content retention.
- Append-only event and mapping-history models.
