# AgentOps

AgentOps is a proactive observability and self-healing platform for a grounded
RAG application. The accepted architecture, frozen MVP, and delivery gates are
in [`docs/architecture`](docs/architecture/README.md).

## Current phase

**Primary deployment target: Amazon EKS**, with private API access and workers
across two zones. See [ADR-030](docs/architecture/adrs/ADR-030-eks-primary-migration.md)
and the [migration runbook](docs/operations/eks-primary-migration.md).
The existing k3s system is still live and retained for rollback; EKS has not yet
passed deployment or migration acceptance. Use `infra/eks` and
`deploy/helm/agentops` for new deployment work. Do not apply the superseded
`infra/staging/lab.plan` or destroy the old k3s state.

The platform now includes a provider-neutral inference gateway, durable
provider health/quota state, semantic multilingual embeddings, hardened
approval binding, two API/web replicas, probes, namespace-scoped RBAC, and a
production-data-safe reset/reindex workflow. The economical k3s profile remains
the live source during migration; the older three-node/Multi-AZ HA profile is configuration-only
and disabled by default. See the
[reliability implementation report](docs/implementation/reliability-ha-multiprovider-report.md).

The operator UI has since been expanded into a multi-page AIOps command center
using the same modular monolith and existing AWS profile. See the
[command-center report](docs/implementation/command-center-report.md) and
[ADR-029](docs/architecture/adrs/ADR-029-command-center-read-models.md).

## Operator workflow

1. Open **RAG Playground**, upload a TXT or Markdown file, wait for `ready`,
   ask a question, and inspect retrieval scores, citations, model, tokens, and
   latency.
2. Open **Chaos Laboratory**, select a supported scenario, review its bounded
   impact and expiry, and approve or cancel it with the visible action buttons.
3. Observe the correlated incident in **Incidents** and the recorded state,
   evidence, agents, policy, and execution in **Agent Observatory**.
4. Cancel or let the bounded lease expire, verify cleanup, then inspect any
   successfully published record in **Verified Memory**.
5. Review recorded telemetry in **Monitoring**, persisted evaluation runs in
   **Evaluation**, and sanitized runtime status in **Infrastructure**.

## Local checks

```powershell
python tools/project_checks.py
python tools/run_tests.py
cd apps/web; npm run build
```

The checks validate architecture links, the zero-external-inference policy,
secret hygiene, ignored local credentials, and committed configuration files.

## Security and cost invariants

- Never commit `.env.aws`, OpenRouter keys, Terraform state, plans, kubeconfigs,
  or generated evidence.
- External inference budget is exactly `$0`; see
  [ADR-025](docs/architecture/adrs/ADR-025-zero-external-inference-budget.md).
- Automated tests and offline benchmarks use deterministic mock inference.
- Deployed RAG, Investigation Agent, and Remediation Agent route only to
  currently compatible zero-cost providers. If none is available, the UI shows
  a controlled unavailable state; paid fallback and hidden mock fallback are
  forbidden.
- Progressive Terraform applies follow ADR-026; destructive operations always
  require explicit approval.
