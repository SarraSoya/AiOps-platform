# ADR-016: Hybrid chaos injection

- Status: Accepted
- Date: 2026-11-29

## Context

Application-native faults are deterministic and safe but cannot reproduce pod,
network, or resource failures. A full additional chaos platform or AWS Fault
Injection Service would increase cost, privilege, and operational complexity.

## Decision

Use application-native fault leases for bounded latency, errors, memory and CPU
pressure, ingestion failures, model failures, and ephemeral RAG quality
degradation. Use a minimal Chaos Mesh installation for one-pod/container
termination, target-pod stress, and exact-path network delay or loss.

Do not include AWS FIS, EC2 termination, server-node stress, RDS reboot, EBS
detach/corruption, DNS infrastructure mutation, or security-group mutation in
the MVP. Chaos Mesh permissions are restricted to approved `target-app`
resources and cannot modify platform, AgentOps, observability, database, or
backup resources.

RAG degradation uses an experiment overlay and never rewrites source documents,
chunks, embeddings, vectors, or durable production configuration.

## Consequences

- The MVP covers realistic application and Kubernetes failures without AWS
  lifecycle authority.
- Two fault interfaces require a shared typed manifest and cleanup contract.
- Node and managed-database failures are deferred until independent safeguards
  and budget exist.
