# ADR-013: Evidence-driven root-cause analysis tools

- Status: Accepted; amended by ADR-027 and ADR-028
- Date: 2026-11-29

## Context

LLM-only diagnosis is vulnerable to plausible but unsupported explanations.
Investigation tools can also become an authority bypass if they accept arbitrary
commands or queries.

## Decision

Combine deterministic runbook triage, a versioned service dependency graph,
bounded LLM hypothesis generation, and deterministic evidence scoring.

Each hypothesis records supporting and contradicting evidence, an affected
component, a falsifiable test, a confidence band, and status. Only direct
evidence or successful remediation followed by expected recovery can mark a
cause confirmed.

Expose typed, bounded tools for allowlisted metrics, log-query templates,
incident-linked traces, Kubernetes status and events, rollout history, database
health, ingestion queues, RAG quality, configuration diffs, chaos and
maintenance state, cost, and similar verified incidents.

Do not expose arbitrary shell, SQL, CloudWatch queries, Kubernetes manifests, or
general AWS APIs. Treat documents, logs, traces, and tool responses as untrusted
data. Every tool result carries source, collection time, query-template version,
redaction state, truncation state, and a result hash.

## Consequences

- Diagnoses remain traceable to evidence.
- Tool authorization cannot be expanded through prompt content.
- Known failure signatures remain useful when the LLM is unavailable.
- The static dependency graph must be versioned with application changes.
