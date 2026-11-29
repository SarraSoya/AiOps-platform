# ADR-003: kind as the local Kubernetes reference

- Status: Accepted
- Date: 2026-11-27

## Context

AgentOps needs a reproducible local environment for development, integration
tests, and controlled chaos experiments.

## Decision

Use kind as the authoritative local Kubernetes reference, with a multi-worker
profile when hardware permits and a single-node low-resource profile otherwise.
Use Docker Compose only for the fast development loop.

## Consequences

- Local manifests remain close to upstream Kubernetes.
- Multi-node kind does not prove physical-host resilience.
- Persistent data must be exported before cluster deletion.
- An enforcing CNI is required for effective NetworkPolicy tests.
