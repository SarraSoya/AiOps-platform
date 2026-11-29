# ADR-004: PostgreSQL-leased ingestion jobs

- Status: Accepted
- Date: 2026-11-27

## Context

Synchronous ingestion and in-process background tasks lose work during API
failure. A separate broker would add cost and another operational dependency.

## Decision

Create documents, versions, raw blobs, and ingestion jobs in one PostgreSQL
transaction. Workers claim jobs with bounded leases, heartbeat while processing,
and use idempotent stages with bounded retries and a dead-letter state. Do not
introduce a message broker in the MVP.

## Consequences

- Accepted ingestion work survives API and worker restarts.
- Lease expiry and retry behavior require deterministic tests.
- Polling and job-table indexes must be monitored.
- A broker may be introduced later only for measured fan-out or throughput needs.
