---
sessionId: session-261204-024508-xa25
---

# Requirements

### Overview & Goals
Make the existing Analytics & Intelligence dashboard straightforward for authorized SDIX administrators to find and open in both Mini Admin and Django Admin. The dashboard implementation is already in commit `abd9a17` on `feat/private-object-storage`; this scope addresses reachability, role setup, and deployment discoverability rather than rebuilding the report.

### Scope
- **In scope:** clear navigation and operator instructions for both admin surfaces; explain the configured admin paths and required groups; verify authorized access, denied access, and dashboard rendering end to end.
- **Out of scope:** loosening access controls, publishing secret admin paths, adding uninstrumented metrics, changing production credentials, or deploying/merging the feature branch.

### Acceptance Criteria
- An authorized Mini Admin manager can find the link and open the detailed analytics page from the Mini Admin interface.
- An authorized Django administrator can find the link and open analytics from Django Admin.
- Operators can determine the correct configured entry URLs and required roles using secure setup instructions, without exposing secret path values.
- Users without the required role do not see privileged metrics and are denied direct page access.

# Technical Design

### Current Implementation
- Shared server-side aggregation and report generation are in `backend/apps/mini_admin/dashboard_analytics.py`.
- Mini Admin exposes `analytics/` in `backend/apps/mini_admin/urls.py`; `views.analytics` in `backend/apps/mini_admin/views.py` requires the manager role and renders `backend/apps/mini_admin/templates/mini_admin/analytics.html`. The sidebar in `templates/mini_admin/base.html` shows its link only to managers.
- Django Admin exposes a permission-wrapped route in `backend/config/urls.py`, renders `backend/templates/admin/analytics.html`, and configures the Unfold sidebar in `backend/config/settings.py`. Access requires an active staff user who is a superuser or belongs to `Full Django Admin Access`.
- Production paths are intentionally secret and required through `DJANGO_ADMIN_PATH` and `MINI_ADMIN_PATH`; role grants are explicit through `backend/apps/mini_admin/management/commands/mini_admin_access.py`.

### Proposed Changes
Preserve the shared analytics service and existing authorization boundaries. Improve the visible entry points and operator documentation so they explain how to locate each panel using the deployment's configured paths, how to assign the intended groups, and that pushing a feature branch does not deploy the site. Keep secret path values in the deployment secret manager; do not print or publish them. Add route-level regression coverage for the configured current paths, visible links for authorized roles, hidden links and denied requests for unauthorized roles, and successful rendering of the existing report sections.

### Architecture Diagram
```mermaid
graph LR
  MA[Mini Admin manager] --> MR[Configured Mini Admin analytics route]
  DA[Authorized Django Admin user] --> DR[Configured Django Admin analytics route]
  MR --> AV[Shared analytics view and service]
  DR --> AV
  AV --> DB[Server-side aggregate queries]
```

### Risks
The feature may be present in source control but unavailable in the running deployment because the feature branch has not been deployed, the configured secret URL is unknown to the operator, or the user's account lacks the required group. Keep these operational causes distinct from a missing analytics implementation.

# Testing

### Validation Approach
- Test both admin entry routes against the configured URL patterns, rather than assuming fixed `/admin/` or `/mini-admin/` paths.
- Verify dashboard links and analytics sections are visible to permitted users and absent from unauthorized views.
- Verify direct requests for unauthorized users return the existing denied response and do not expose aggregate metrics.
- Run the Mini Admin analytics and relevant configuration tests, Django system checks, migration consistency checks, and whitespace checks; no migration is expected.

# Delivery Steps

### ✓ Step 1: Document secure analytics access and operator setup
Operators can identify the correct analytics entry point and provision the intended access without disclosing secret URLs.

- Update `docs/security/mini-admin.md` with the Mini Admin and Django Admin analytics routes as path templates using `MINI_ADMIN_PATH` and `DJANGO_ADMIN_PATH`, not literal secret values.
- Explain the corresponding role requirements: `Mini Admin Manager` for Mini Admin analytics and staff plus superuser status or `Full Django Admin Access` for Django Admin analytics.
- Document the existing `mini_admin_access` command options for granting those groups and note that pushing `feat/private-object-storage` does not itself deploy the application.

### ✓ Step 2: Strengthen analytics navigation in both admin surfaces
Authorized users have an unmistakable route to the existing full analytics report from either admin interface.

- Review and adjust `backend/apps/mini_admin/templates/mini_admin/base.html` and `dashboard.html` so the manager-only Analytics & Intelligence entry is clear and discoverable without adding charts back to the concise operational dashboard.
- Review and adjust `backend/config/settings.py`, `backend/templates/admin/index.html`, and the Unfold sidebar configuration so authorized Django administrators can discover the analytics route consistently.
- Preserve the existing access checks in `backend/apps/mini_admin/views.py` and `backend/apps/mini_admin/dashboard_analytics.py`; do not make secret routes public or relax role checks.

### ✓ Step 3: Verify configured route access and visible report content
Regression tests demonstrate that authorized operators can open the report and unauthorized accounts cannot see or retrieve its data.

- Extend `backend/apps/mini_admin/test_dashboard_analytics.py` and `backend/apps/mini_admin/tests.py` for route resolution, navigation visibility, required-group access, and analytics report rendering through both admin surfaces.
- Cover non-default configured path patterns where test settings permit, and ensure tests do not depend on production secret values.
- Run the focused analytics/configuration tests, Django checks, migration drift check, and diff whitespace check; report deployment and static-asset publication as separate operational gates.

### ✓ Step 4: Diagnose and fix the reported analytics page error
Review the analytics templates and their route, view, configuration, service, and static-asset wiring; correct the evidenced cause without weakening access checks or exposing configured paths.

- Inspect both admin analytics pages and all directly related templates, routes, views, settings, and analytics tests.
- Reproduce the reported failure using the configured URL names and role-gated test clients; distinguish a code/rendering defect from a stale or incorrect URL.
- Add or update focused regression coverage for the confirmed defect, then run relevant analytics tests and checks.