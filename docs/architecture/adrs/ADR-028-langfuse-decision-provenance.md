# ADR-028: Langfuse agent decision provenance

- Status: Accepted
- Date: 2026-11-29
- Amends: ADR-009, ADR-013, ADR-014, ADR-015, ADR-020, ADR-022, ADR-023, ADR-024, ADR-025

## Context

CloudWatch and OpenTelemetry cover application and infrastructure operation but
do not provide a focused view of LLM generations, memory retrieval, agent
handoffs, tool use, or authorization decisions.

## Decision

Use Langfuse Cloud free tier through `langfuse==5.2.0`. It is an optional,
failure-isolated OpenTelemetry observation sink, never a workflow, approval,
execution, or source-of-truth dependency. No Langfuse infrastructure is hosted
in AWS.

Create hierarchical observations for `agent`, `generation`, `retriever`,
`tool`, `chain`, `evaluator`, `guardrail`, and discrete events. Correlate only
opaque `incident_id`, `trace_id`, `span_id`, `agent_id`, `action_id`, and
`experiment_id`. Record sanitized structured inputs and outputs, actual model
and provider, routing policy, token use, latency, exact-zero external cost,
memory candidates and selection, evidence links, graph routing, policy checks,
approval outcome, execution, rollback, and verification.

Do not export credentials, source documents, raw logs, private chain-of-thought,
unredacted prompts, approval identities, or Kubernetes secrets. A deterministic
redactor and size limit run before export. CI, automated tests, offline replay,
and default development disable export. Missing credentials, quota exhaustion,
network errors, and Langfuse outages are swallowed into bounded local telemetry
status and never interrupt incident processing.

OpenTelemetry owns trace context, CloudWatch owns operational telemetry and
alarms, Langfuse visualizes agent/LLM decisions, PostgreSQL owns authoritative
records, S3 owns immutable evidence, and React owns operational workflows. The
application does not duplicate the Langfuse trace interface.

## Consequences

- Decision provenance is inspectable without granting the vendor authority.
- Free-tier quotas require sampling, truncation, and bounded flush queues.
- Cloud export remains opt-in until credentials are configured out of band.

## References

- [Langfuse SDK overview](https://langfuse.com/docs/observability/sdk/overview)
- [Langfuse observation types](https://langfuse.com/docs/observability/features/observation-types)
