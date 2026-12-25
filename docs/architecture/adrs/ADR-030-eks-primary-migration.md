# ADR-030: EKS as the primary AWS deployment

- Status: Accepted; implementation gated on lab workload identity and runtime acceptance
- Date: 2026-12-26

## Decision

Amazon EKS replaces single-node k3s as the intended primary deployment. This supersedes ADR-007's default topology and the temporary eight-hour EKS staging proposal. The existing k3s system remains the live system until migration acceptance and a write-fenced traffic cutover. No automatic eight-hour EKS teardown is permitted. Retiring k3s requires separate user approval.

Use a private EKS API, existing lab VPC/subnets and cluster/node roles, and two zonal managed node groups. The primary Terraform root is `infra/eks`; state is separate from k3s and the superseded staging root. Deletion protection and prevent_destroy guard the primary cluster. Nodes are sized at t3.xlarge to accommodate PostgreSQL and telemetry with failover headroom subject to runtime load tests.

Run FastAPI, React, ingestion, incident intake, LangGraph and the stateless AWS broker on EKS with two replicas. SQS remains the existing durable regional event queue and S3 retains versioned document objects. No parallel consumers may run against the production queue during rehearsal. CloudNativePG manages two PostgreSQL/pgvector instances in separate zones using retained encrypted gp3 storage. Preserve the source database major version and vector extension version through initial restore; schema/extension upgrades are separate changes.

Prometheus, Alertmanager, Grafana, Loki and Tempo receive retained persistent volumes; OpenTelemetry gateway has two replicas. Persistent telemetry is not equivalent to telemetry HA: single-instance backends and zonal EBS volumes have recovery limitations that must be reported.

Use scoped EKS Pod Identity roles for the EBS CSI driver and broker. Existing core lab roles lack the necessary pod trust. Do not widen shared LabRole trust or place temporary voclabs credentials in pods. A lab administrator must provide approved identities if creation is restricted. Until then the primary profile cannot be fully applied.

## Data and release safety

Restore-verified encrypted backups precede migration. Rehearsal uses a separate database and queue, mutation gates stay closed, and the old environment remains authoritative. Final cutover fences all writers and consumers, takes a final backup, restores and reconciles data, then moves traffic. After EKS accepts writes, rollback requires reverse data reconciliation; routing to an old database alone would lose data.

The user's later instruction to deploy removes the request to wait for the remaining credit balance. Recurring charges are still reported; no affordability claim is possible without the lab balance and expiration date. The course controls lifetime and session availability, so permanent architecture does not imply uninterrupted operation beyond Learner Lab limits. External inference remains exactly $0, with confirmed Groq Free billing and OpenRouter zero-price fallback.
