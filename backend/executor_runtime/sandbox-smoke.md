# Executor sandbox proof of concept (fixed smoke workload)

This is a small, opt-in validation of Docker's explicit gVisor runtime selection.
It does **not** execute researcher-provided code, accept arbitrary commands, stage
research data, or dispatch SDIX execution attempts.

## Preconditions

- A dedicated, disposable Linux VM/host; never a production web/API host.
- Linux with cgroup v2, Docker, and gVisor `runsc` registered as a Docker runtime.
- Firewall and host egress policy configured independently. No public inbound access.
- A small test image already present locally, identified by an immutable SHA-256 digest.
  Do not pull images as part of the smoke test. Use only an image reviewed by the operator.
- Operator has reviewed the host and understands the smoke test is not a security certification.

## Run

Dry-run (no container start):

    python backend/executor_runtime/sandbox_smoke.py

Execute only when deliberately opted in:

    SDIX_SANDBOX_TEST_IMAGE='IMAGE@sha256:64_HEX_DIGEST' \
      python backend/executor_runtime/sandbox_smoke.py --run

Replace the example with the exact digest-pinned image present on the dedicated host.
The program rejects tags and never accepts a user command.

## Fixed container controls

- Explicit `--runtime=runsc`; no normal Docker fallback
- `--network=none`
- read-only root filesystem; non-root UID/GID
- all Linux capabilities dropped; no-new-privileges
- CPU, memory, PID and 45-second host-side timeout bounds
- temporary scratch only, bounded and mounted noexec/nosuid/nodev
- no host mounts, Docker socket, credentials, environment secrets, or input datasets
- fixed workload checks the root filesystem is read-only and scratch works

The test validates command configuration and a few basic filesystem properties.
It does not prove network isolation, syscall isolation, kernel safety, resource
accounting, or resistance to malicious workloads. Those require dedicated,
independently reviewed integration tests and security assessment before researcher
code execution is considered.

## CI

Unit tests validate command construction and digest enforcement without Docker,
network access, or starting a container.
