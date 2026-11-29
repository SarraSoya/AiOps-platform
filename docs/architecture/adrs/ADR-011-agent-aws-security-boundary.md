# ADR-011: Agent and AWS authority boundary

- Status: Accepted
- Date: 2026-11-29

## Context

The Learner Lab provides a broad existing `LabRole`. Giving it directly to an
LLM, AgentOps process, or every Kubernetes pod would allow actions far beyond
the remediation scope.

## Decision

Require IMDSv2 and set the EC2 metadata response hop limit to one so ordinary
pods cannot retrieve node-role credentials. A dedicated, non-agent AWS broker
is the only workload permitted to use node credentials. It exposes typed,
resource-bound operations rather than a general AWS SDK or shell.

AWS broker allowlist:

- Put/get objects only in configured AgentOps S3 prefixes.
- Receive, change visibility, and acknowledge only the configured SQS queues.
- Publish only the ten metrics in `AgentOps/Application`.
- Write only configured CloudWatch log groups.
- Run read-only CloudWatch metric/log queries for an existing incident.
- Refresh ECR authentication for the host container runtime.

The broker cannot create, terminate, resize, start, or stop AWS resources; alter
IAM, security groups, networks, bucket policies, budgets, or Terraform; return
credentials; or expose a generic API execution method. S3 deletion requires an
approved cleanup workflow.

Kubernetes tool tiers:

- **Automatic read-only:** get/list/watch approved target resources, metrics,
  logs, events, rollout history, health, job state, and redacted evidence.
- **Bounded automatic remediation:** recreate one unhealthy stateless pod in the
  `target-app` namespace, at most once per workload per ten minutes, only outside
  chaos/maintenance and only when the PDB remains satisfied. Verification and
  automatic rollback/circuit breaking are mandatory.
- **Human approval required:** deployment rollback, replica change, worker pause,
  ingestion requeue, document quarantine, concurrency change, RAG configuration
  change, or any action with user-visible or cost impact.
- **Forbidden:** arbitrary shell, cluster-admin, node reboot/drain, platform or
  observability mutation, database schema/drop/delete, secret retrieval or
  display, IAM/network/security changes, Terraform apply/destroy, AWS resource
  lifecycle actions, evidence deletion, and budget override.

An LLM can propose only a typed action. A deterministic policy executor validates
incident ID, evidence, target, scope, bounds, approval, cooldown, TTL, and budget
before calling a narrowly scoped Kubernetes service account or AWS broker.

## Consequences

- Broad lab credentials remain isolated from the agent reasoning loop.
- Automatic remediation is intentionally small and reversible.
- High-impact actions remain explainable, approved, and auditable.
- k3s lacks native EKS pod identity, so the broker and IMDS boundary require
  dedicated security tests.
