# Isolated Executor Runtime Foundation

## Scope

This milestone prepares and validates a dedicated executor host for a gVisor-based proof of concept. It is preflight and deployment guidance only. It does not launch containers or run researcher workloads.

## Trust boundaries

- Django and its database remain the control plane. Executor hosts receive no database credentials.
- Executor agents communicate with the control plane over HTTPS with machine authentication.
- Workload sandboxes are disposable, one per attempt, and must not share writable paths.
- Host administrator access is separate from executor-agent identity.
- Sandboxes must not access Docker/containerd sockets, host filesystem mounts, host namespaces, or credentials.

## Runtime candidate

The first prototype candidate is gVisor (runsc) integrated with Docker. This is a candidate, not a security guarantee. Compatibility, threat coverage, resource enforcement and operational behavior must be tested on the actual deployment host before enabling workloads.

Required baseline:
- Linux host with cgroup v2.
- Docker Engine with runsc configured.
- gVisor installed from an authenticated official source and version reviewed/pinned during deployment.
- Dedicated non-production host/VM, separate from web/API and inspection workers.
- No public inbound access to the executor agent; outbound API access allowlisted.
- Host firewall and cloud network policy default-deny.
- No secrets passed to research workloads in the initial MVP.
- Workload root filesystem read-only, non-root UID, no capabilities, no privilege escalation, no host PID/network namespaces.
- Per-job CPU, memory, PID, disk, wall-clock and output limits.
- Scratch storage encrypted where supported, isolated per attempt, and cleaned after teardown.
- Images pinned by digest; no mutable image tags in execution plans.
- Inputs staged read-only and checksum-verified.
- No package installation or source fetching inside sandboxes; use a separate controlled image pipeline.
- Sandbox egress disabled. Exceptions require review, allowlist, expiry and logging.

## Read-only preflight

Run on a dedicated candidate host:

    python backend/executor_runtime/preflight.py


For automation:

    python backend/executor_runtime/preflight.py --json

The script checks host OS, cgroup v2, gVisor presence/version, Docker daemon reachability/runtime registration, and scratch capacity. It may create the configured scratch directory but never starts a container or executes user code. Default scratch is /var/lib/sdix-executor/scratch. Provision it deliberately.

A passing preflight is not a security certification; it verifies prerequisite availability only.

## Runtime launch policy (design, not active)

Every workload launch must be reviewed against a deny-by-default policy:
- Explicit runtime runsc.
- No privileged mode; drop all Linux capabilities; no-new-privileges.
- Read-only root filesystem.
- No host mounts, devices, sockets, or namespace sharing.
- Bounded scratch/tmpfs; non-root user.
- Host policy such as seccomp/AppArmor where supported.
- Network disabled.
- Explicit CPU, memory, PID and timeout limits.
- Image digest and input checksums verified before launch.
- No credentials or environment dumps.
- Teardown and scratch cleanup verified before releasing capacity.

Ordinary Docker isolation is not assumed sufficient for hostile code. If gVisor is unavailable or unsupported, stop and evaluate microVM/Kata rather than silently falling back to standard containers.

## Rollout gates

1. Preflight passes on a disposable host.
2. Verify runtime registration and runsc version from approved source.
3. Build a no-network, no-secret test harness.
4. Prove resource limits and cleanup.
5. Test filesystem isolation and denied network behavior.
6. Conduct adversarial escape and supply-chain review.
7. Review telemetry and incident kill switch.
8. Only after gates pass, permit controlled test workloads.

## Explicit non-goals

No worker loop, job dispatch, sandbox creation, data staging, artifact transfer, or researcher-code execution is added here. This is intentionally a host-readiness tool and security contract.
