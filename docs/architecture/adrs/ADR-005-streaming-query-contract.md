# ADR-005: HTTP streaming query contract

- Status: Accepted
- Date: 2026-11-27

## Context

Question answering benefits from token streaming, but WebSockets and durable
token event infrastructure are unnecessary for the MVP.

## Decision

Use a versioned HTTP POST query endpoint with SSE-formatted events consumed by
streaming fetch. Persist the request, evidence, configuration versions, timings,
final answer, citations, and outcome, but not every token. Cancel generation when
the client disconnects. Support idempotent retries, not exact token resumption.

## Consequences

- The protocol remains simple and proxy-friendly.
- Interrupted streams can be retried but cannot resume from an exact token.
- Timeouts and cancellation must propagate to remote inference providers.
- Durable streaming remains a future option if evaluation demonstrates a need.
