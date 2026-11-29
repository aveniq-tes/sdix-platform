# Persisted artifact review API

The API exposes review metadata and human decisions to privileged organization members.

- **List:** `GET /api/v1/organizations/{organization_id}/artifact-reviews/`
- **Filter:** add `?status=review_pending` (or blocked, approved, rejected)
- **Detail and timeline:** `GET /api/v1/organizations/{organization_id}/artifact-reviews/{review_id}/`
- **Decision:** `POST /api/v1/organizations/{organization_id}/artifact-reviews/{review_id}/decision/`

Decision JSON:

```json
{
  "decision": "approve",
  "reason": "Reviewed the output and accept it for the next workflow stage.",
  "manifest_sha256": "<exact 64-character digest from the review>"
}
```

Authentication uses the existing session/Bearer API-key mechanism. API keys require `artifact_reviews.read` for GET and `artifact_reviews.write` for POST. Only active owners, administrators and auditors can access review queues. The decision service independently enforces reviewer roles.

This API deliberately does **not** accept client-submitted intake reports, expose quarantine references, download files, render previews, or publish approved artifacts.
