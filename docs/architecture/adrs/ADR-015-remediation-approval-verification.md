# ADR-015: Remediation approval and verification

- Status: Accepted; amended by ADR-027 and ADR-028
- Date: 2026-11-29

## Context

Executing a command successfully does not prove that an incident was repaired.
Duplicate workers, stale evidence, repeated actions, and weak approvals can turn
self-healing into an outage amplifier.

## Decision

Classify actions as R0 read-only, R1 bounded automatic, R2 human-approved, or R3
forbidden. The only R1 action in the MVP is recreating one unhealthy stateless
pod under ADR-011 constraints. Approval binds to the hash of one exact action
and expires after ten minutes.

Before execution validate incident state, evidence freshness, target identity,
PDB and replica constraints, maintenance and chaos policy, cooldown, action
budget, approval, rollback, and cost guard. Use per-workload locks and action
idempotency keys.

Verification requires readiness, health checks, original symptom recovery,
three consecutive healthy one-minute signal windows, no new critical alarm, and
no RAG quality or dependency regression. Failed verification stops automation,
executes a safe rollback when defined, verifies the rollback, and escalates.

Limit automatic remediation to one action per workload per ten minutes, two
failed actions per incident, and three actions per workload per hour. Rollback
failure disables automation for that workload.

Ordinary chaos and maintenance suppress automatic remediation. A self-healing
experiment can enable one explicitly approved action through a signed,
time-bounded experiment manifest.

## Consequences

- Remediation is measured by verified outcome rather than command completion.
- Duplicate and concurrent execution cannot repeat an action blindly.
- The automatic action surface begins deliberately small.
- Additional automatic actions require benchmark evidence and a new ADR.
