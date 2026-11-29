# ADR-014: Verified incident memory

- Status: Accepted; amended by ADR-027 and ADR-028
- Date: 2026-11-29

## Context

AgentOps should learn from incidents without turning guesses, failed actions, or
untrusted model output into authoritative memory.

## Decision

Use three memory tiers:

- PostgreSQL for incidents, event IDs, hypotheses, tool calls, approvals,
  actions, verification, and runbook versions.
- Versioned S3 objects for bounded logs, traces, metric snapshots,
  configuration diffs, benchmark reports, and post-incident evidence.
- pgvector plus lexical search for redacted summaries of resolved and verified
  incidents only.

Each memory record includes symptoms, verified cause, environment and
configuration versions, successful and failed actions, verification evidence,
rollback outcome, human review state, and quality score.

Memory retrieval filters on verified status, component, environment, failure
class, and compatible configuration. Retrieved memory can suggest hypotheses but
cannot authorize an action. Unverified incidents and raw model reasoning are not
promoted.

## Consequences

- Memory poisoning risk is reduced.
- Incident evidence remains reproducible and content-addressed.
- Human review or deterministic verification is required before learning.
- No separate graph or vector database is introduced.
