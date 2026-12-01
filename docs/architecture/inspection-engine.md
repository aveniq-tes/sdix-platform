# Common Inspection Engine — Design v0.2

## Goal
Use one run coordinator and finding/report contract with specialized inspectors. A run is bound to an immutable dataset version and a scanner-clean artifact. Inspectors do not modify source data.

## Inspector contract
Each inspector exposes `name`, `version`, `supported_formats`, `validate(context)`, `inspect(context)`, and `normalise(result)`. The coordinator selects the inspector based on detected format, enforces resource limits, stores findings, and produces a run summary.

## Structured-data MVP
CSV and JSON records:
- column/schema and row-count profiling
- missing values and empty fields
- duplicate rows and duplicate identifiers (when a candidate key is declared)
- type/format inconsistencies
- numeric summaries and outlier flags (statistical signals, not proof of error)
- suspicious values, common encoding/format issues
- sensitive-pattern indicators (e.g. email/phone), without publishing matched values
- cross-field and metadata consistency checks

## Finding contract
Each finding includes code, category, severity, title, description, recommendation, confidence (optional), and a structured locator. Locators identify version, row/record, column/field, or metadata path. Avoid storing raw sensitive values in finding text.

## Lifecycle
Run states: queued, running, completed, failed, cancelled. Findings are immutable inspector outputs. Human review is stored separately as append-only review events: open, acknowledged, resolved, false_positive, with reviewer and rationale. A completed run does not approve the dataset or its rights.

## Security
- Only scanner-clean artifacts may be inspected.
- Inspection limit: 20 MiB and 25,000 records per run (`MAX_ROWS` in `inspectors.py`). Runs are queued through a transactional outbox and executed by a Celery worker; larger workloads need the limits raised deliberately and re-tested.
- Use safe standard-library parsing only; no code execution, macros, archive extraction, or unrestricted network.
- Parser exceptions produce failed runs, not partial approval.
- Findings and locators are tenant-scoped and disclosure-controlled.
- AI explanations must be tied to finding IDs and evidence; uncertainty must be explicit.

## MVP sequence
1. Run model and state machine.
2. Structured CSV inspector.
3. JSON record inspector.
4. Finding storage and summary API.
5. Review events.
6. Tests for quality signals, limits, PII redaction, and tenant isolation.

## Non-goals
No automatic correction, no blanket trust score, no rights approval, no scientific truth certification, and no public release of raw findings.


## Implementation status
Inspection is implemented for scanner-clean CSV/JSON artifacts with a 20 MiB cap and a 25,000-record limit, queued through an outbox and run by a Celery worker. It reports schema/type profiles, missingness, duplicates, numeric summaries and IQR flags, and email/phone patterns without copying raw matched values into findings. Findings are immutable and reviews append-only. Runtime tests exist and pass locally; CI status is tracked separately. The record limit is deliberately low: parser and resource isolation are not yet in place, so raise it only after they are.
