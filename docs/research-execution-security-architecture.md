# SDIX Isolated Research Execution Architecture

## Status

Architecture proposal and implementation boundary. This document does not enable arbitrary code execution.

## Goal

Allow researchers to run code against a selected immutable research snapshot and execution environment while protecting SDIX, other tenants, datasets, credentials, and infrastructure from untrusted workloads.

## Trust boundaries

1. **Web/API control plane**: Django authenticates the researcher, checks organisation/project membership and write scope, validates the snapshot/environment binding, approval state, quota and policy, then records an execution request. It must never execute research code.
2. **Dispatch layer**: durable outbox/queue transports an execution identifier and minimal routing metadata. Queue payloads must not contain dataset bytes, secrets, or unrestricted user parameters.
3. **Executor service**: separately deployed service with a distinct service identity. It claims jobs only through an authenticated, narrow protocol. It must not share Django credentials, database superuser credentials, host mounts, or the inspection worker's trust.
4. **Sandbox**: one disposable isolation boundary per run. The sandbox receives only explicitly staged inputs and a pinned runtime image; it cannot access the executor host or neighbouring jobs.
5. **Artifact intake**: sandbox output is treated as hostile. Intake enforces output count/size limits, file-type policy, malware scanning where available, checksums, and safe storage. Artifacts are not served inline by default.

## Threat model

Assume research code, dependency packages, repositories, parameters, and generated output may be malicious or compromised. Protect against:
- reading another tenant's data or credentials;
- exfiltration over unrestricted network access;
- host/container escape and access to host sockets or mounts;
- resource exhaustion (CPU, RAM, disk, process count, wall time);
- supply-chain compromise and mutable image/dependency references;
- forged executor results or replayed status callbacks;
- secrets leaking through logs, error output, environment profiles, or artifacts;
- unsafe output files, archive bombs, path traversal and content-type spoofing;
- unauthorized execution, cancellation, or result retrieval.

## Non-negotiable isolation controls

### Sandbox
- Prefer a hardened sandbox technology with a strong kernel boundary (evaluate gVisor, Kata Containers, or microVMs against deployment platform constraints); ordinary containers alone are not assumed sufficient for hostile code.
- Disposable per execution; no shared writable filesystem between jobs.
- No privileged mode, host PID/network namespaces, host mounts, Docker/container runtime socket, or capabilities beyond the minimum.
- Read-only root filesystem; dedicated bounded scratch volume.
- CPU, memory, disk, process count, wall-clock and output-size limits.
- Default-deny outbound network. Any future egress exception must be reviewed, narrowly allowlisted, logged and time-bounded.
- No inbound ports or public IP for workload.
- Run as non-root with a fixed UID/GID.
- Sandbox destruction and scratch cleanup after completion, failure, or timeout.

### Inputs and provenance
- Stage only dataset versions and artifacts explicitly selected in the execution snapshot.
- Verify checksums before mounting or exposing inputs.
- Inputs are read-only.
- Resolve environment profiles to immutable runtime/image digests; reject mutable tags.
- Source must resolve to a full immutable revision; dependency lockfiles must be checksum-verified.
- Do not fetch arbitrary source repositories or packages from inside the sandbox. Build images in a separate controlled build pipeline, with scanning and policy checks.

### Secrets
- Never store secret values in execution environment profiles, snapshots, parameters, or queue messages.
- Use a dedicated secret broker only after a job is authorized; issue short-lived, narrowly scoped secrets.
- The first execution MVP should receive no secrets.
- Mask secrets in logs and never persist raw environment dumps.

### Executor identity and protocol
- Executor service uses a separate machine identity (prefer workload identity or mTLS, not shared static bearer tokens).
- Claims are lease-based and short-lived; executor must heartbeat to renew.
- All status/result callbacks include execution ID, lease ID, idempotency key and authenticated executor identity.
- Reject expired leases, duplicate completion, invalid transitions, cross-tenant IDs, and callbacks whose inputs do not match stored snapshot/environment hashes.
- Executors never receive broad database credentials; use the control-plane API.

## Execution lifecycle

Planned -> queued -> running -> succeeded | failed | cancelled

Additional internal conditions:
- queued job may be cancelled before claim;
- running cancellation sends a termination request and sandbox teardown is verified;
- lease expiry makes a job eligible for recovery, but re-execution requires an explicit retry policy and a new attempt record;
- terminal states are immutable; retries create linked attempts rather than rewriting history.

## Proposed control-plane contract (not implemented by this document)

- Researcher request: approve/queue a planned execution with policy and quota validation.
- Executor claim: claim only compatible queued jobs; return lease and minimal job descriptor.
- Heartbeat: renew lease and report bounded progress.
- Completion: submit exit status, sanitized logs reference and output manifest.
- Failure: submit a controlled error code and sanitized diagnostic reference.
- Cancel: researcher/admin requests cancellation; executor acknowledges and tears down.
- Result retrieval: project-scoped, permission checked, artifact scanning status required.

No endpoint should accept arbitrary executor credentials from user input. Executor enrollment and credential rotation are operator-controlled.

## Audit and reproducibility

Every transition is an append-only audit event: requested, approved, queued, claimed, heartbeat, cancellation requested, completed/failed, lease expired, retried, output accepted/rejected. Record executor identity, attempt, timestamps, environment hash, snapshot hash, policy version, sandbox/runtime image digest and output checksums. Never include secrets or raw dataset values in audit metadata.

## MVP deployment sequence

1. **Architecture and threat-model review** (this document).
2. Implement durable execution dispatch and attempt/lease records in the control plane, without launching user code.
3. Implement a small executor service with machine identity, claim/heartbeat/callback protocol and no code execution, then test replay, tenant boundaries and lease expiry.
4. Deploy a sandbox proof-of-concept in an isolated environment; test resource limits, default-deny networking, filesystem isolation and teardown.
5. Enable a controlled Python runtime with no network, no secrets, limited staged inputs, and strict output limits.
6. Add policy-managed images, package/build pipeline, R runtime, optional GPU jobs, and reviewed network access only after security validation.

## Rollout gates

Do not enable execution in production until:
- isolation escape tests and resource exhaustion tests pass;
- egress is confirmed blocked by default;
- secrets are absent from job payloads and logs;
- output intake tests cover traversal, oversized files, archives and malicious content;
- executor authentication, lease expiry, replay protection and cross-tenant tests pass;
- monitoring alerts on stuck jobs, executor loss and sandbox cleanup failures;
- operators have documented incident response and emergency kill-switch procedures.

## Explicit non-goals

This architecture does not currently execute code, install dependencies, fetch repositories, provide GPUs, or allow unrestricted internet access. Execution environments and execution plans remain metadata until the isolated executor is implemented and security-reviewed.
