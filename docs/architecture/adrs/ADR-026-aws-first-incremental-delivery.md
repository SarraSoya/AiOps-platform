# ADR-026: AWS-first incremental delivery

- Status: Accepted; runtime inference revised 2026-12-01
- Date: 2026-11-29
- Amends: ADR-003 and ADR-024 implementation sequencing only

## Context

The frozen MVP originally scheduled Terraform packaging in Phase 7 and the first
AWS apply in Phase 8. The implementation authorization now requires each
vertical capability to be provisioned and tested on AWS as it is built, while
retaining the $40 planned AWS cap, the $10 reserve, and the $0 external
inference budget.

## Decision

Adopt AWS-first incremental delivery. Each phase may add only the AWS resources
needed by that phase, after a read-only inventory, a reviewed Terraform plan,
security-policy checks, and a prospective cost ledger. Existing academic lab
resources are discovery-only and are never imported into Terraform or modified.

Phase 1 uses the accepted `ebs_pgvector` profile because the active Learner Lab
policy does not currently authorize RDS creation. Its minimum infrastructure is
one `t3.large` k3s node in the default VPC, encrypted gp3 root and PostgreSQL
volumes, one private versioned S3 bucket, and one project security group. The
node has an eight-hour automatic shutdown deadline. It does not create an ALB,
NAT Gateway, EKS cluster, RDS database, ECR repository, or new IAM resource.

The deployed slice uses real `openrouter/free` generation through the governed
model gateway for RAG, investigation, and remediation. The API key is installed
as `OPENROUTER_API_KEY` in the least-privilege `openrouter-inference` Secret and is never embedded
in a bundle or Terraform state. Automated in-cluster tests explicitly use the
deterministic mock; separate live acceptance performs three real zero-cost calls
and verifies actual model, provider, token, latency, tool-call, and cost records.
Embeddings remain on the pinned local CPU model.

Kind remains the local Kubernetes portability reference. It is no longer a
mandatory predecessor to the first AWS vertical slice. Local unit tests and
static checks still run before every apply, and later phases retain their
existing safety and evaluation gates.

## Consequences

- Deployment evidence is collected against the real target environment earlier.
- Infrastructure remains small because services are added only when a phase
  needs them.
- Stopped EC2 instances retain EBS cost, so every phase reports active and
  parked projections.
- The frozen product scope, security boundary, remediation authority, data
  ownership, benchmark rules, and external-inference policy do not change.

