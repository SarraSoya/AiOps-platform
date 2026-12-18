# ADR-027: LangGraph controlled multi-agent orchestration

- Status: Accepted; real tool calling revision 2026-12-01
- Date: 2026-11-29
- Supersedes: ADR-012 orchestration mechanism
- Amends: ADR-001, ADR-013, ADR-014, ADR-015, ADR-020, ADR-021, ADR-023, ADR-024

## Context

The original MVP planned one custom controller with bounded LLM hypothesis
steps. The approved revision requires two specialized agents while preserving
deterministic authorization, bounded execution, durable recovery, and the
modular monolith.

## Decision

Use LangGraph `StateGraph` inside the existing Python backend. The graph has two
LLM-capable nodes only:

- `investigation_agent` retrieves compatible verified memory and produces
  structured hypotheses with supporting, contradicting, and missing evidence.
- `remediation_agent` consumes the investigation result and proposes typed
  actions with expected outcome, risk, rollback, and alternatives.

Both nodes call the governed gateway with `openrouter/free` and a forced
function tool. `submit_investigation` and `submit_remediation` expose strict,
bounded JSON Schemas. Returned arguments are treated as untrusted proposals:
the investigation node accepts only cited IDs from direct supporting evidence,
and the remediation node accepts only the incident component in `target-app`.
Invalid or missing calls become inconclusive or a proposal that deterministic
authorization rejects. No model tool has direct Kubernetes, SQL, shell, AWS, or
network authority.

The schemas are strict at the application boundary (`additionalProperties` is
false, required fields and incident-scoped enums are explicit, and every
argument is revalidated). The optional OpenAI-compatible provider-level
`strict` flag is deliberately omitted because the OpenRouter free router can
otherwise have no compatible tool-capable route. This does not relax local
validation or deterministic authorization.

Deterministic nodes own intake, triage, evidence scoring, risk classification,
authorization, execution, verification, rollback, escalation, and memory
publication. There is no LLM supervisor, recursive delegation, free-form agent
chat, arbitrary shell, SQL, Kubernetes, or AWS tool.

Use `langgraph==1.2.24` and
`langgraph-checkpoint-postgres==3.2.1`. Production graphs compile with
`PostgresSaver`; setup uses autocommit and dictionary rows, strict MessagePack
deserialization is enabled, and the incident UUID is the checkpoint thread ID.
LangGraph checkpoints are resumable execution snapshots. The existing
PostgreSQL incident, evidence, approval, action, verification, memory, and audit
tables remain authoritative business records. Nodes write authoritative records
idempotently before returning checkpoint updates, so a replay cannot repeat a
side effect.

The shared state is typed and carries identifiers and bounded structured data,
not raw credentials or unbounded logs. Both agents share the existing maximum
of three reasoning rounds, eight tool calls, two LLM calls, and three minutes.
Graph recursion is capped. R2 uses `interrupt()` after the approval request is
durably recorded and resumes with `Command(resume=...)`; R3 terminates rejected.

Retain a deterministic single-agent compatibility graph as an evaluation
configuration, not a service.

## Consequences

- ADR-012's custom orchestration implementation is superseded; its business
  states and deterministic ownership rules remain binding.
- Specialization can be compared experimentally without expanding execution
  authority.
- Checkpoint retention and schema compatibility require operational controls.
- LangGraph failure cannot authorize or execute an action outside the policy
  engine.

## References

- [LangGraph Graph API](https://docs.langchain.com/oss/python/langgraph/graph-api)
- [LangGraph persistence](https://docs.langchain.com/oss/python/langgraph/persistence)
- [LangGraph interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts)
