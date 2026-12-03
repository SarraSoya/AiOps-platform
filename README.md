# AgentOps

AgentOps is a proactive observability and self-healing platform for a grounded
RAG application. The accepted architecture, frozen MVP, and delivery gates are
in [`docs/architecture`](docs/architecture/README.md).

## Current phase

The frozen MVP is complete and its AWS node is parked. The RAG slice, governed
zero-cost model gateway, managed incident path, controlled LangGraph recovery,
independent chaos cleanup, deterministic evaluation, backup/restore rehearsal,
and final drift checks passed. See the
[final AWS report](docs/implementation/phase-8-9-report.md).

The operator UI has since been expanded into a multi-page AIOps command center
using the same modular monolith and existing AWS profile. See the
[command-center report](docs/implementation/command-center-report.md) and
[ADR-029](docs/architecture/adrs/ADR-029-command-center-read-models.md).

## Command-center demo

1. Open **RAG Playground**, upload a TXT or Markdown file, wait for `ready`,
   ask a question, and inspect retrieval scores, citations, model, tokens, and
   latency.
2. Open **Chaos Laboratory**, select a supported scenario, review its signed
   manifest, type the final eight hash characters, and launch it.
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
- Deployed RAG, Investigation Agent, and Remediation Agent use real
  `openrouter/free` inference and fail closed if free capacity is unavailable.
- Progressive Terraform applies follow ADR-026; destructive operations always
  require explicit approval.
