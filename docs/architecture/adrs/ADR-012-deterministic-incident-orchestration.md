# ADR-012: Deterministic incident orchestration

- Status: Accepted historical; orchestration mechanism superseded by ADR-027, business states and bounds retained
- Date: 2026-11-29

## Context

AgentOps needs flexible diagnosis without allowing an LLM or agent swarm to own
workflow state, retry indefinitely, or invoke unrestricted actions.

## Decision

Use one AgentOps controller codebase in incident-intake, orchestrator,
policy-executor, and verification-worker modes. Persist the workflow in
PostgreSQL and execute work through leased jobs.

Use the state machine:

`DETECTED -> TRIAGED -> INVESTIGATING -> DIAGNOSIS_PROPOSED ->
REMEDIATION_PROPOSED -> AWAITING_APPROVAL|AUTO_AUTHORIZED -> EXECUTING ->
VERIFYING -> RESOLVED|ROLLED_BACK|ESCALATED|INCONCLUSIVE`.

Deterministic code owns transitions, authorization, execution, and verification.
An LLM participates only in bounded evidence summarization and hypothesis steps.
Each investigation permits at most three reasoning rounds, eight tool calls, two
LLM calls, and three minutes before escalation. The model gateway selects a
model using the configured `auto_free`, `free`, or `fixed_free` mode from
ADR-023 and ADR-025;
the controller does not calculate prompt complexity or choose a model itself.

Use a deterministic mock provider for automated tests, offline replay, and
offline benchmarks. Real-model quality evaluation may use only validated
zero-priced models under hard zero-price ceilings. External inference has a $0
budget. Authorization, action risk, and remediation decisions remain
deterministic regardless of which free model is selected.

## Consequences

- Work resumes safely after controller failure.
- Agent swarms and recursive delegation are excluded from the MVP.
- Insufficient evidence produces `INCONCLUSIVE`, not an invented diagnosis.
- A future workflow engine requires measured evidence that PostgreSQL jobs are
  insufficient.
