# ADR-001: Modular monolith with process separation

- Status: Accepted; amended by ADR-027
- Date: 2026-11-27

## Context

AgentOps needs realistic application failure boundaries without the operational
cost and coordination burden of premature microservices.

## Decision

Use a React web application and a modular FastAPI backend. Run the same backend
image in separate API and ingestion-worker modes. Keep ingestion, retrieval,
generation, evaluation, fault injection, and persistence as explicit internal
modules rather than independent network services.

## Consequences

- API and worker resources, scaling, and failures are isolated.
- One codebase and image reduce versioning and deployment complexity.
- Internal interfaces must remain explicit and testable.
- A module becomes a microservice only when measurements justify the split.
