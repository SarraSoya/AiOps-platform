# ADR-019: Recovery objectives and distributed resilience

- Status: Accepted
- Date: 2026-11-29

## Context

The default cluster has one k3s server. The optional worker enables application
failover tests but does not make the control plane highly available.

## Decision

Set initial objectives of two minutes for stateless pod and ALB target recovery,
five minutes for ingestion or AgentOps worker recovery, 20 minutes for server
replacement with RDS, and 30 minutes with self-hosted PostgreSQL. Accepted jobs
and persisted incident work have zero intended RPO. Self-hosted PostgreSQL uses
hourly `pg_dump` backups to versioned S3, giving up to one-hour RPO.

When the optional worker is enabled, use two API replicas, cross-node preferred
anti-affinity, a PodDisruptionBudget with `minAvailable: 1`, and both EC2 nodes
as ALB targets. Do not claim control-plane HA. Worker EC2 stop remains an
explicit operator action, never an AgentOps action.

Use explicit deadlines, graceful shutdown, bounded concurrency, circuit
breakers, idempotent jobs, backpressure, and one retry owner per operation.

## Consequences

- Recovery objectives are measurable but are not production availability
  guarantees.
- Server failure remains the dominant recovery boundary.
- RDS and self-hosted PostgreSQL have different RPO/RTO evidence and must be
  reported separately.
