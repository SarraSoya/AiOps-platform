# ADR-024: MVP scope freeze and change control

- Status: Accepted; scope revision explicitly authorized by ADR-027 and ADR-028
- Date: 2026-11-29

## Context

Layers 1 through 7 now define the target application, AWS topology,
observability, incident delivery, agentic investigation, safe remediation,
chaos, evaluation, and inference strategy. Implementation needs a stable target
that fits the Learner Lab's $50 total budget.

## Decision

Freeze the MVP described in `docs/architecture/mvp-scope.md`. Implement it in
the gated phases in `docs/architecture/implementation-plan.md`.

An MVP change requires an ADR amendment when it changes a security boundary,
data ownership, deployment topology, externally billed service, remediation
authority, benchmark validity rule, or the planned AWS cap. Small implementation
details may change without an ADR when they preserve the accepted contracts and
budgets.

Architecture acceptance does not authorize provisioning. The first Terraform
apply, every destructive action, and any increase to a paid inference or AWS
limit still requires explicit user approval under the existing ADRs.

## Consequences

- Delivery can proceed without reopening settled architecture in every phase.
- Deferred features stay visible instead of entering the MVP through incidental
  implementation choices.
- A failed RDS permission check can select the already-approved EBS PostgreSQL
  profile without expanding scope.
