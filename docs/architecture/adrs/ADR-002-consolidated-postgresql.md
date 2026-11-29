# ADR-002: Consolidated PostgreSQL and pgvector data plane

- Status: Accepted; amended by ADR-008
- Date: 2026-11-27

## Context

The MVP needs durable document metadata, chunks, vectors, job state, and query
evidence. Raw document storage is amended by ADR-008 for the AWS deployment.

## Decision

Use PostgreSQL with pgvector for metadata, document versions, chunks, embeddings,
job state, query evidence, configuration versions, and incident memory. Limit
uploads to 25 MB initially. Under ADR-008, raw document bytes are stored in S3;
PostgreSQL stores their immutable object version, checksum, size, and state.

## Consequences

- Document metadata and job creation remain atomic in PostgreSQL.
- Object upload uses idempotency and orphan cleanup rather than a cross-service
  transaction.
- PostgreSQL is a critical dependency and must have tested backup and restore.
- Storage, connections, and vector-index health require explicit limits and
  telemetry.
- Database portability is preserved between conditional RDS and the confirmed
  self-hosted PostgreSQL fallback.
