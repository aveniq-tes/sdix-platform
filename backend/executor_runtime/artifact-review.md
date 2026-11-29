# Artifact review gate

This is a fail-closed review helper, not a web endpoint or automatic publishing feature.

## Required order

1. Verify manifest hash and each file's path, regular-file status, size, and SHA-256.
2. Validate a small safe format subset: UTF-8 text/Markdown, JSON, and bounded CSV.
3. Run a malware scanner supplied by the host through the scanner callback.
4. Only a report with status `eligible_for_human_review` can be approved.
5. Record an explicit human decision with reviewer identity and reason.

## Fail-closed states

- `blocked`: manifest or file integrity failed.
- `blocked_validation`: invalid or unsupported format. Images, PDFs, and Parquet are intentionally not parsed here.
- `blocked_scanner_missing`: no malware scanner integration supplied.
- `blocked_scan`: scanner says infected, returns anything other than `clean`, or raises.
- `eligible_for_human_review`: integrity and bounded validation pass and scanner returns `clean`.
- `approved` / `rejected`: explicit human decision, not an automatic state.

## Limits and boundaries

- Text validation is capped at 2 MiB; CSV is bounded by row/column limits.
- No rendering, preview, archive extraction, execution, or publication.
- The scanner callback must be a trusted host-side integration. Do not invoke a scanner from inside the sandbox or allow it to execute artifact content.
- The report/decision helpers are not persistence, authentication, authorization, or audit-log integration. Production must store immutable review events in the SDIX database and enforce reviewer permissions.
- A scan clean result does not prove a file is harmless. Human review and downstream controls remain necessary.
