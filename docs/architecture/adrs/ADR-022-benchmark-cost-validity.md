# ADR-022: Benchmark cost and validity controls

- Status: Accepted; amended by ADR-028
- Date: 2026-11-29

## Context

AWS metering is delayed and experimental failures can invalidate a comparison.
The account must retain a $10 reserve and planned AWS expenditure must remain
below $40.

## Decision

Maintain a prospective ledger from resource runtime and planned telemetry and an
observed ledger from actual runtime, provider usage, and later Cost Explorer
reconciliation. Stop starting AWS benchmark runs at $36 projected cumulative
spend. The remaining $4 inside the planned cap absorbs delayed metering and
cleanup. External inference cost is fixed at $0 under ADR-025; a positive charge
is both a policy violation and an invalidating configuration failure.

A run is invalid only for integrity failures such as ground-truth leakage,
cleanup failure, telemetry coverage below 95%, configuration or model drift,
runner failure, clock failure, or a budget abort before injection. Incorrect
detection, diagnosis, remediation, rollback, or timeout is a valid failed result.

Report valid, failed, and invalid counts; median, p95, range, paired differences,
and confidence intervals only when sample size supports them. Do not claim
statistical significance from three AWS repetitions.

## Consequences

- Delayed AWS billing cannot silently consume the reserve.
- Experimental-integrity problems remain visible.
- Failures cannot be selectively removed to improve reported performance.
