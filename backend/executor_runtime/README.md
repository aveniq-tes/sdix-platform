# Executor host preflight

This directory contains a read-only readiness checker for a dedicated SDIX executor host.

From repository root:

    python backend/executor_runtime/preflight.py
    python backend/executor_runtime/preflight.py --json
    python -m unittest discover -s backend/executor_runtime -p 'test_*.py'

It does not start containers, execute researcher code, or change runtime configuration. The scratch check may create the configured directory. A passing result is not a security certification.
