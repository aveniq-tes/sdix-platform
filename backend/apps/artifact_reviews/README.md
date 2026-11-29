# Persisted artifact review

Trusted review-gate results are persisted with an immutable manifest snapshot/digest. Passing reports enter review_pending; failed gates remain blocked. Only active organization owners, administrators, or auditors may decide. Decisions are one-way, reason-required, digest-bound, and create both append-only review events and organization audit events. No files are exposed, previewed, downloaded, or served. This is service/model groundwork only: HTTP API, project linking, scanner deployment, storage integration and UI remain future work.
