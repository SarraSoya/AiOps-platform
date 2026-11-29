# ADR-020: Manifest-driven benchmark architecture

- Status: Accepted; amended by ADR-027 and ADR-028
- Date: 2026-11-29

## Context

Ad hoc demonstrations cannot establish whether AgentOps detects, diagnoses, or
repairs incidents reliably. Evaluation must preserve ground truth, environment
versions, cost, and experimental integrity.

## Decision

Use a deterministic benchmark runner separate from AgentOps. It can execute an
already-approved manifest, collect evidence, calculate metrics, validate cleanup,
and publish results. It cannot diagnose, remediate, approve actions, reveal
ground truth, or alter infrastructure.

Provide three evaluation levels: offline replay with deterministic mocks, local
kind integration, and manually approved AWS validation. Run replay with at least
ten deterministic seeds where applicable, kind scenarios five times, and
critical AWS scenarios three times.

Every run records dataset, scenario, seed, Git commit, image digests, deployment
and Terraform references, application and RAG configuration, prompt and runbook
versions, requested routing mode, actual selected model and provider, model
parameters, candidate-pool hash, infrastructure, fault manifest, time, and
budget. Comparative benchmark suites use `fixed` mode; routed modes may be
evaluated only as explicitly labelled routing experiments. Store small summaries
in PostgreSQL and immutable versioned evidence bundles in S3.

## Consequences

- Results are attributable to exact code, configuration, and environment.
- AWS validation remains bounded and cannot be started by CI.
- Offline replay supplies statistical depth without cloud or fault-injection
  cost.
