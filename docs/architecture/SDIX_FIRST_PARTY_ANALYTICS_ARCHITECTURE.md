# SDIX First-Party Analytics Architecture Assessment

**Status:** Assessment complete; the target pipeline below is a recommendation pending explicit approval. It does not amend accepted ADR-009 or authorize implementation changes.

## Purpose and boundaries

SDIX analytics should turn authorized platform activity and authoritative domain records into useful organization-scoped insights by default. It remains an operational intelligence capability, not a new business source of truth, a general BI warehouse, or a mechanism for granting access. Metrics must explain their source, calculation, scope, reporting period, freshness, and version where applicable. Missing history or unsupported facts must remain visible as gaps or empty states, never as invented zeros.

PostgreSQL remains the authoritative transactional store. Analytics reads stored domain outcomes and recorded relationships; it must not reimplement inspection, readiness, policy, trust, or lineage decisions. The recommendation separates domain writes, event capture, derived read models, analytics APIs, and presentation while keeping each derived view rebuildable from authorized authoritative information.

## Current implementation

- `backend/apps/analytics/` provides organization-scoped, bounded live PostgreSQL aggregations for intake/inspection, stored readiness assessments, and trust/evidence. Requests use the existing authentication, tenant resolution, API-key scope, purpose, input validation, and throttle controls.
- Metric definitions record their source, calculation, reporting period, and organization scope. Responses expose freshness, reporting-period details, limitations, and explicit empty/partial states. A calculation-version field is not currently evident in the metric contract.
- The organization mini-admin view presents trends, tabular alternatives, definitions, and empty/partial states. It is a presentation of authorized analytics, not the data authority. The platform-wide mini-admin/Django Admin dashboard remains separate from organization analytics.
- Current domain records include intake artifacts, inspection runs/findings, immutable readiness assessments, claim/evidence assessments, lineage records, policy decisions, grant events, and audit events. Their existence does not imply that every historical transition is captured or already included in analytics.
- `AuditEvent` is append-only and intentionally stores allowlisted metadata; it is not a comprehensive event stream. Scan and inspection outboxes dispatch domain workflows and are not an analytics event contract. Current analytics has no historical snapshot/read-model pipeline.
- Existing structured inspection profiling is bounded but limited: CSV/JSON processing is capped by current file-size, row, column, and numeric-column limits. This is not a general large-dataset profiling pipeline.

## Recommended target: hybrid live and event-derived analytics

Retain live PostgreSQL aggregates for current, well-supported metrics. Where event-time history or durable snapshots are required, propose separate, versioned domain facts written transactionally with the authoritative change. An idempotent Celery consumer can then maintain organization-scoped PostgreSQL read models and historical snapshots. This is a proposed extension, not an accepted implementation decision.

```mermaid
graph LR
    D[Authoritative domain transaction] --> O[Versioned domain analytics outbox]
    O --> C[Idempotent Celery consumer]
    C --> R[Organization-scoped PostgreSQL read models and snapshots]
    D --> L[Live bounded PostgreSQL aggregates]
    L --> A[Authorized analytics API]
    R --> A
    C --> P[Isolated bounded profiling worker]
    P --> R
    A --> F[Organization visualization]
```

### Responsibilities and data flow

1. **Domain transactions:** Domain applications remain authoritative for state transitions and decisions. A proposed analytics event is emitted only for a meaningful, committed domain fact; it does not change domain behavior or copy full domain records.
2. **Event outbox:** Store a minimized, versioned event in the same database transaction as its source change so commit/rollback applies to both. The analytics event contract is distinct from workflow dispatch outboxes and selective audit records. See [the event model](SDIX_ANALYTICS_EVENT_MODEL.md).
3. **Processing:** Celery consumers validate the schema and organization scope, deduplicate by stable event identity, and update rebuildable aggregates/snapshots. Retries and replay must be safe and observable. Consumers read stored outcomes rather than rerunning decision logic.
4. **Read models and snapshots:** Begin with PostgreSQL, separate from transactional tables by schema/model and access patterns as appropriate. Record calculation/schema versions and as-of timestamps. Retain the source event identity or an equivalent traceable provenance reference without copying sensitive source payloads.
5. **Live aggregates:** Keep bounded SQL aggregation for supported current-state and period metrics where the database source is authoritative and its historical limitations are disclosed. Do not silently substitute a snapshot for a live value or vice versa.
6. **Profiling:** Process only authorized structured artifacts in isolated, resource-bounded workers. Publish minimized statistics with explicit provenance and profiling version; profiling is not validation, readiness, or trust.
7. **API and visualization:** Continue the existing organization-scoped API and mini-admin presentation boundary. Expose aggregate read models through the same authorization and purpose controls; never rely on client-side tenant filtering.

## Workload and storage strategy

Live PostgreSQL queries are appropriate while measured query costs and freshness needs remain within the current bounded query contract. Proposed event-fed read models reduce repeated aggregation work and preserve event-time trends that current-state tables cannot reconstruct. Both must remain organization-scoped, bounded, and rebuildable.

PostgreSQL remains the transactional authority and the initial analytics read-model store. Do not add a separate analytics database, event bus, or embedded analytical engine at this stage. Evaluate those only when measured volume, query latency, freshness objectives, retention, and operational requirements demonstrate that PostgreSQL/Celery no longer meets the approved service objectives. DuckDB may be evaluated for controlled file-based worker workloads, not assumed as a service-wide replacement.

Analytics requests must not create unbounded scans on transactional tables. Continue server-side aggregation and bounded periods/buckets; introduce snapshots or materialization only with measured evidence, explicit operational ownership, tenant scoping, rebuild procedures, and staleness disclosure. Define queue lag, processing failures, snapshot completeness, and freshness as operational signals before relying on asynchronous data.

## Security and governance constraints

- Resolve exactly one organization on the server and enforce ownership at every source, event, and read-model boundary. Do not expose cross-organization aggregates or permit client-selected tenant scoping.
- Reuse existing authentication, active membership/API-key scopes, purpose allowlists, throttling, and source-domain authorization. Analytics cannot grant permissions or bypass policy.
- Minimize event and read-model content: exclude raw records, private object keys, filenames, checksums, claim/evidence text, and user identifiers unless separately approved and demonstrably required. Follow classification, retention, and deletion requirements.
- Keep audit immutable; ensure analytics access and processing are auditable through existing controls without turning the selective audit log into a high-volume metrics stream.
- Review small-group exposure, differencing, and inference risks before returning distributions or cross-domain aggregates. Apply suppression or other controls when justified; preserve explicit unavailable/partial states rather than inferring values.
- Keep profiling outputs separate from validation findings, readiness assessments, and Trust Passport state. A profile describes observed data; only existing domain processes make those decisions.

## Approval and decision gates

The following remain recommendations for review: transactional analytics outboxes, Celery consumers, PostgreSQL read models/snapshots, additional calculation/schema versioning, and isolated profiling workers. No source changes, dependencies, migrations, native modules, analytics database, or infrastructure are part of this assessment. ADR-009 remains unchanged unless and until the proposed extension is explicitly approved.

Before implementation approval, confirm event ownership and coverage per domain, privacy/classification and retention policy, replay and deletion behavior, expected freshness and volume, worker isolation/resource limits, read-model rebuild/operations ownership, and authorization/purpose behavior. Keep the live implementation where it is sufficient and label historical metrics unavailable until reliable source history exists.

Related assessments: [event model](SDIX_ANALYTICS_EVENT_MODEL.md), [metric catalog](SDIX_ANALYTICS_METRIC_CATALOG.md), [native computation evaluation](SDIX_NATIVE_ANALYTICS_EVALUATION.md), and [dataset profiling strategy](SDIX_DATASET_PROFILING_STRATEGY.md).