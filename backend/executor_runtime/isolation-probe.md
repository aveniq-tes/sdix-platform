# Sandbox isolation probe

This is an operator-run probe for a dedicated disposable Linux executor host.
It uses only a fixed benign Python script inside a preloaded, trusted, digest-pinned
image. It does not accept source code or run queued research attempts.

## Prerequisites

- Disposable dedicated host, never the Django/API production host.
- gVisor `runsc` registered with Docker.
- A reviewed Python test image preloaded and pinned by immutable digest.
- No secrets or datasets present on the host/container.
- Operator understands this is not a certification and the network probe is limited.

## Dry run

    python backend/executor_runtime/isolation_probe.py

## Explicit run

    SDIX_SANDBOX_TEST_IMAGE='IMAGE@sha256:64_HEX_DIGEST' \
      python backend/executor_runtime/isolation_probe.py --run

The fixed test attempts three checks:
1. A write to the container root filesystem must be blocked.
2. Temporary scratch must permit a write and cleanup.
3. A connection attempt to a fixed external address must fail.

The container uses explicit runsc, network none, read-only root, non-root,
capabilities dropped, no-new-privileges, PID/memory/CPU bounds, a bounded
scratch tmpfs, and a 20-second host timeout.

## Limitations

A blocked connection attempt is not comprehensive proof of network isolation.
The write test combines non-root permissions with a read-only root filesystem.
Resource limits are checked in the Docker configuration, not exhaustively stressed.
Do not use adversarial workloads, real data, credentials, or production hosts.
A security review and stronger integration testing are required before user code runs.
