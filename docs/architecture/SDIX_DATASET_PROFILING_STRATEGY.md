# SDIX Dataset Profiling Strategy Assessment

**Status:** Proposed strategy for approval; no profiling dependency, worker, storage model, or infrastructure is introduced here. Current inspection profiling remains the only implemented baseline described below.

## Purpose and decision boundary

Profiling automatically describes selected, authorized structured data with bounded statistics so organizations can understand shape and change over time. It does not decide whether data is valid, safe, ready, trustworthy, legally usable, or authorized. Those decisions remain in their existing domain workflows and cannot be inferred from a profile.

Current inspection code computes a summary and findings together in an `InspectionRun`. Any future profile result must have a clearly typed/provenance boundary so descriptive statistics are not promoted to validation findings or decision inputs by accident. This document proposes that boundary; it does not change current inspector behavior.

## Current supported scope and limits

`backend/apps/inspection/inspectors.py` currently profiles only detected CSV and JSON artifacts, after the artifact is scanner-cleared. Intake may allow other artifact types such as text, but that does not make them supported structured profiling formats. Parquet and newline-delimited JSON are not current supported inspector formats.

| Current control | Implemented behavior |
| --- | --- |
| Maximum artifact size | 20 MiB (`MAX_BYTES`); size and SHA-256 are verified against artifact metadata before results are accepted. |
| Maximum records | 25,000 (`MAX_ROWS`). |
| Maximum columns | 100 (`MAX_COLUMNS`). |
| Numeric summaries | At most 25 numeric columns (`MAX_NUMERIC_COLUMNS`). |
| Findings | At most 250 persisted findings (`MAX_FINDINGS`). |
| CSV | Streamed parsing in multiple passes; numeric values are retained for selected columns, and duplicate-row detection retains seen row tuples within the row cap. |
| JSON | Entire content is read and decoded under the byte limit; accepted shapes are a top-level list, or an object whose `records` or `data` value is a list of objects. Rows are materialized in memory. |
| Current summary candidates | Format, record/column counts, missing-value count, duplicate-row count, inferred schema/type counts, missing counts/ratios, numeric count/minimum/maximum/mean/median, and sensitive-pattern counts for email/phone-like strings. The inspection summary also stores verified byte size, checksum, and a private storage key as internal provenance; these are not analytics outputs. |
| Current findings | Schema/data-quality/statistical/privacy signals, including empty headers, duplicate headers, mixed types, high missingness, IQR outliers, duplicate rows, and email/phone-like patterns. Raw email/phone values are omitted, but findings can contain column names and row locators. |

These are implementation bounds, not a production-scale capacity claim. JSON's full-buffer parse, retained row sets/numeric values, exact duplicate detection, and current findings are not safe to scale simply by raising the limits. Exact distinct counts and correlation metrics are not currently provided by this inspector.

## Proposed processing flow

1. **Authorize and scope:** Resolve the caller to one organization and require the existing dataset/artifact authorization and governed purpose. Derive artifact, dataset version, and organization from authoritative ownership; never trust a client-supplied storage path, checksum, or tenant ID.
2. **Select input:** Profile only explicitly supported structured formats and scanner-cleared immutable artifact versions. Verify artifact identity, size, and content digest before parsing. Do not follow external URIs or accept arbitrary paths/URLs.
3. **Dispatch asynchronously:** Use an isolated, resource-bounded worker rather than a web/API request process. The existing inspection Celery worker is a starting boundary but is not, by itself, proof of a hardened sandbox or a dedicated profile-worker design.
4. **Parse safely:** Stream/chunk input where the format permits; enforce byte, row, column, nesting/depth, field-length, CPU, wall-clock, memory, temporary-storage, and output-size bounds. Abort with a typed partial/error state on limit or malformed input; do not publish partial statistics as complete.
5. **Calculate a versioned profile:** Use approved deterministic definitions and record source version, profile schema/algorithm versions, selected fields, processing time, and completeness. Do not rerun or modify domain validation/readiness/trust rules.
6. **Minimize and persist:** Persist only approved aggregates and provenance in a protected, organization-scoped store or a separately approved profile result. Never store or log raw rows as an analytics artifact. Apply retention and deletion consistently to source references, worker scratch, profile records, caches, and snapshots.
7. **Publish carefully:** Return only authorized aggregates. Default organization analytics to organization-level, privacy-reviewed outputs, not raw records, per-row findings, or a full dataset profile. Make absent profile, unsupported format, empty dataset, incomplete processing, and partial aggregate distinct states.

## Bounded-memory strategy for future scale

Large-file behavior must be measured and controlled per parser and statistic; “streaming” does not guarantee bounded memory if an algorithm retains every value or unique row.

- **Incremental counts and missingness:** Maintain row/column counts, null/missing counts, and type-frequency counts per column in one pass. Keep headers/schema dimensions within a strict cap. Define missing tokens explicitly rather than guessing that every empty-looking string is missing.
- **Numeric summaries:** Update count, min, max, sum, and numerically stable moments online. Exact median/quantiles require retained/sorted data; use a bounded, versioned quantile sketch or reservoir sample for large inputs and publish method/error semantics. Do not label an estimate as exact.
- **Distinct values:** Exact unique counts need memory proportional to cardinality. Use exact sets only below a configured budget; otherwise use a reviewed bounded sketch with an explicit error range, algorithm version, and suppression policy. Never return category values by default.
- **Duplicate rows:** Exact duplicate rates require retaining row fingerprints or external sorting/storage. Use a bounded hash structure with a defined collision policy only under a memory cap; otherwise use a sampled/approximate method explicitly labelled as such, or mark the metric unavailable. Do not retain raw row tuples indefinitely.
- **CSV:** Process rows incrementally, validate consistent row widths and quoting/encoding, and stop at resource limits. Use bounded chunks for operations requiring multiple passes; if the object cannot be safely reread/verified, stage it only in access-controlled temporary storage with guaranteed cleanup.
- **JSON:** Current JSON arrays are fully materialized. For larger inputs, evaluate a streaming parser for the same approved JSON array/object shapes; treat NDJSON as a separate format requiring explicit support and schema/version contract. Enforce maximum nesting depth, keys/columns, string lengths, and item count. Reject malformed or structurally ambiguous data deterministically.
- **Correlation:** Do not compute all pairwise correlations by default; cost and disclosure rise with column count. If approved, select numeric fields under a cap, define missing-value handling and minimum sample size, use bounded online covariance or a validated library, and expose no per-record pairs or causal interpretation.
- **Worker isolation:** Apply CPU/memory/time limits, bounded concurrency and queue depth, per-tenant fairness, private temporary paths, no outbound network by default, least-privilege read-only source access, and operational alerts. Treat parser crashes and timeouts as contained task failures. Avoid temp data in shared/public mounts and clean it on success, failure, cancellation, and worker restart.

## Candidate profile outputs

Statistics below are candidates, not current guaranteed outputs. Each must define its denominator, completeness, null policy, algorithm/version, precision, and suppression before release.

| Candidate | Safe interpretation and implementation condition |
| --- | --- |
| Row/record and column counts | Count parsed rows and schema fields; distinguish header-only/empty records from parse failure. |
| Column types and schema consistency | Report inferred/observed type frequencies and compatible schema fingerprints; do not assume inferred type is the domain's declared semantic type. Avoid exposing sensitive field names by default. |
| Missing-value distributions | Count missing values and ratio per approved field; state which tokens count as missing and suppress small denominators where they may disclose sensitive facts. |
| Duplicate rate | Exact only when the chosen bounded/external method proves it; otherwise label as approximate and disclose method and error. |
| Unique-value counts | Exact only within an explicit budget; otherwise approximate with documented error. Do not expose the values or low-frequency categories. |
| Numeric distributions | Count/min/max/mean plus approved quantiles or histograms; normalize units/precision and identify sampling/sketch method. Outliers are statistical flags, never automatic errors. |
| Sensitive-pattern indicators | Return only sufficiently aggregated category counts after privacy review. Do not expose matching values, row numbers, raw identifiers, or exact field names by default. |
| Dataset-version comparisons | Compare profiles for immutable adjacent `DatasetVersion` records, using compatible schema/profile versions. Report added/removed/type-changed fields and bounded aggregate deltas; distinguish missing/incompatible profiles from “no change.” |

`DatasetVersion.record_count` and `schema_snapshot` are recorded metadata, but the metric catalog does not establish that every value comes from a verified profiler. A future profile must preserve the difference between source-declared metadata and values computed from parsed content.

## Version comparisons and provenance

For each completed profile, the proposed result contract should identify:

- Organization and immutable dataset-version/artifact reference (restricted; never a public storage key).
- Source content version/digest reference needed to prove which bytes were profiled, stored under the source-data classification and not exposed in organization aggregates.
- Profile algorithm version, output schema version, parser/library versions where they affect the result, and calculation method (exact, sampled, or sketch-based).
- Generated time, source as-of time, completion/partial/error state, applied limits, and a reason code for any truncation.
- Per-statistic denominator, units, missing-value policy, precision/approximation information, and lineage to a stable field/schema identity. Avoid raw field values.

Compare profiles only when algorithm versions and schemas are compatible or when a versioned normalization step justifies comparison. If a method changes, recompute or label the break; do not create an apparent trend by mixing incomparable versions. If no comparable prior profile exists, return a first-version/no-baseline state, not zero change.

## Privacy, security, and governance

- Only process datasets for an authorized purpose and organization. Enforce authorization before enqueueing and again before result retrieval; tenant IDs in tasks are not authorization tokens.
- Keep raw artifact content in its existing private storage boundary. Workers receive only the scoped artifact they need, verify it before processing, and cannot access unrelated tenant files.
- Default to statistics, not examples. Exclude raw cell values, row data, checksums, storage keys, filenames, source URIs, user identities, and free-text profile fields from organization analytics.
- Treat the current inspector's verified checksum and `verified_storage_key` as restricted internal provenance. Do not copy these fields from `InspectionRun.summary` into an organization-facing profile or read model.
- Field names, category labels, numeric extrema, histogram bins, missingness, and uniqueness can themselves reveal sensitive information. Classify them, minimize precision/detail, set minimum group/sample-size thresholds, suppress rare categories, and review differencing/inference risks before release. Do not assume aggregation alone prevents re-identification.
- Keep temporary files, logs, exception details, outbox/broker messages, cached results, and profile storage subject to retention, access control, and deletion policy. Do not write raw values or full parser payloads to logs.
- Existing findings may contain a column name, row number, value bounds, or other locator; they are not appropriate for organization-wide aggregate analytics by default. The current inspection response/security contract remains authoritative for findings access.

## Keep profiling separate from decisions

- **Profiling** describes observed structure/distributions for a particular immutable input and algorithm version.
- **Inspection/validation** records findings from existing inspector rules. Current code writes a profile summary and findings together in an inspection run; this co-location must not be interpreted as every descriptive statistic being a failed validation or decision.
- **Readiness** remains the immutable outcome of the readiness engine and its stored snapshot. Profiling cannot create, replace, or infer a readiness outcome.
- **Evidence and Trust Passports** remain governed evidence and claim assessments. A profile is not evidence that a claim is true and must not update passport content or status.
- **Policy/access** remains authoritative for permission and purpose. A profile result grants no access and cannot bypass a policy decision.

## Approval gates

Before broader profiling is approved, agree on supported formats, max sizes/records/columns and concurrency, output schema and calculation versioning, exact-versus-approximate semantics, sensitive-field handling, authorized use cases, worker isolation and resource budgets, result retention/deletion, empty/partial/error states, and a representative correctness/performance benchmark. If these conditions are not met, keep the current parser limits and mark larger profiling as unsupported rather than relaxing bounds or returning unverified results.

Related assessments: [first-party analytics architecture](SDIX_FIRST_PARTY_ANALYTICS_ARCHITECTURE.md), [event model](SDIX_ANALYTICS_EVENT_MODEL.md), [metric catalog](SDIX_ANALYTICS_METRIC_CATALOG.md), and [native computation evaluation](SDIX_NATIVE_ANALYTICS_EVALUATION.md).