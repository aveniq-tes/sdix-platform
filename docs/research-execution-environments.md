# Research execution environment registry

SDIX records the technical environment needed to reproduce a research computation. This stage creates environment profiles and execution plans; it does **not** execute user-supplied code.

## Environment profiles

Create and list profiles within a research project:

- `GET /api/v1/projects/{project_id}/execution-environments/`
- `POST /api/v1/projects/{project_id}/execution-environments/`

A profile records the runtime and version, optional immutable container image digest, source repository and full commit revision, dependency lockfile URI and SHA-256, declared dependencies, hardware requirements, and the names of environment variables expected by the program.

Secret values, API tokens, passwords, and credential contents must never be placed in environment profiles. SDIX stores variable names only.

Profiles are immutable and versioned. If the runtime, dependencies, source revision, or hardware requirements change, create the next version under the same profile name.

## Execution plans

Create and list execution plans:

- `POST /api/v1/projects/{project_id}/executions/`
- `GET /api/v1/projects/{project_id}/executions/`
- `GET /api/v1/projects/{project_id}/executions/{execution_id}/`

Every plan is bound to:
- A reproducibility snapshot belonging to the same project.
- An execution environment belonging to the same organisation.
- The exact snapshot SHA-256 checksum.
- An entrypoint and JSON parameter object.

The plan starts in the `planned` state. Its input identity and parameters are immutable. The model defines a controlled lifecycle for a future trusted executor.

## Security boundary

This stage deliberately does not run code, build containers, fetch repositories, or install packages. Running untrusted research code inside the Django web process or the existing inspection worker would create an unacceptable security boundary.

A future execution service must use isolated, disposable sandboxes with resource limits, network policy, secret injection, image verification, output scanning, and a separate worker identity. Only then should plans be dispatched for execution.
