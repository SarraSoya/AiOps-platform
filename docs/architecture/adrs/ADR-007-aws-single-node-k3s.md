# ADR-007: AWS k3s topology and cost boundary

- Status: Accepted
- Date: 2026-11-29

## Context

The platform must run in a restricted AWS Learner Lab with $50 total remaining
budget. Planned AgentOps spend must remain below $40 and retain $10 as reserve.
Read-only discovery confirmed EC2, EBS, S3, ECR, ALB, CloudWatch, Lambda,
EventBridge, Scheduler, SQS, Secrets Manager, and cost APIs. Bedrock is denied.
RDS PostgreSQL can be described, but `CreateDBInstance` remains conditionally
restricted and cannot be verified without an apply.

## Decision

Use one `t3.large` Amazon Linux 2023 instance as the default single-node k3s
server and worker. Use On-Demand capacity, Standard CPU credits, IMDSv2, and a
30 GiB encrypted gp3 root volume at baseline performance.

Allow one optional `t3.medium` k3s agent through `worker_count = 0 | 1` for
bounded distributed-resilience and ALB failover experiments. It is not a highly
available control plane. Its runtime has a separate cost cap and defaults to
zero.

RDS is conditional. If an explicitly approved apply confirms permission, use
PostgreSQL 16.16, Single-AZ `db.t4g.small`, 20 GiB **gp2**, private networking,
RDS-managed credentials, and pgvector. Learner Lab documentation restricts the
RDS storage profile to gp2, even though the regional RDS catalog offers gp3.
EC2 EBS remains gp3 because encrypted gp3 creation was directly confirmed by
AWS `DryRun`. If RDS creation fails, use PostgreSQL/pgvector on a dedicated
encrypted 20 GiB gp3 EBS volume.

ALB is optional until a valid ACM certificate and TLS hostname exist. It is
created only for active HTTPS or failover experiments and removed when parked.
No NAT Gateway, EKS, GPU, public PostgreSQL, or public Kubernetes API is used.
Keep kind as the local reference environment.

Bedrock is excluded. Use deterministic mock inference for offline evaluation
and the zero-cost OpenRouter modes in ADR-023 and ADR-025 for remote inference.
External inference has a strict $0 budget and cannot consume AWS credit or
trigger any paid-model charge.

## Cost and lifecycle guardrails

- Planned AWS spend must stay below $40; $10 remains unallocated reserve.
- The optional worker is enabled only for bounded experiments. At 150 hours of
  continuous use with RDS and ALB it approaches the cap and is therefore not a
  general operating mode.
- EC2 receives an automatic shutdown timer.
- RDS stop limits and automatic seven-day restart are treated as cost hazards.
- ALB cannot be stopped and must be deleted when parked.
- EBS, S3, ECR, secrets, logs, and snapshots are included in persistent-cost
  reporting.
- Cost alerts trigger at $20, $30, $36, and $40.
- External inference must report $0. Any positive reported cost is a policy
  violation that disables remote inference; AWS credit is never used for it.
- A reviewed Terraform plan and explicit approval are required before the first
  apply and before destructive changes.

## Consequences

- The default node is not highly available.
- The optional worker permits application failover experiments but server loss
  still removes scheduling and reconciliation.
- A three-server k3s control plane is deferred as unaffordable.
- RDS reduces operational work only when lab permissions allow it.
- State survives through RDS or EBS backups and S3 evidence, not through node HA.
