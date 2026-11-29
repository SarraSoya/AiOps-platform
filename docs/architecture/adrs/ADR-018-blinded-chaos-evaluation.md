# ADR-018: Blinded chaos and self-healing evaluation

- Status: Accepted
- Date: 2026-11-29

## Context

Chaos annotations are needed to protect anomaly baselines, but showing the
injected target and cause to AgentOps would invalidate RCA evaluation.

## Decision

Maintain separate operational-control and blinded-investigation views. Detectors
receive experiment timing and baseline-exclusion state. During a blinded run,
AgentOps receives normal telemetry but not the fault type, target, expected root
cause, or cleanup implementation. Store ground truth in a protected S3 prefix
and reveal it only after diagnosis and remediation are finalized.

Ordinary chaos suppresses automatic remediation. A self-healing evaluation may
permit exactly one pre-approved action through a signed manifest that defines
the workload, maximum attempts, expected recovery, rollback, verification, and
TTL. AgentOps cannot create, broaden, or extend an experiment.

## Consequences

- RCA accuracy measures evidence-based investigation rather than annotation
  leakage.
- Experiment windows and cooldown remain excluded from healthy baselines.
- Non-blinded demonstrations cannot be reported as RCA benchmark results.
