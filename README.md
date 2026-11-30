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

## Local checks

```powershell
python tools/project_checks.py
python tools/run_tests.py
```

The checks validate architecture links, the zero-external-inference policy,
secret hygiene, ignored local credentials, and committed configuration files.

## Security and cost invariants

- Never commit `.env.aws`, OpenRouter keys, Terraform state, plans, kubeconfigs,
  or generated evidence.
- External inference budget is exactly `$0`; see
  [ADR-025](docs/architecture/adrs/ADR-025-zero-external-inference-budget.md).
- Automated tests and offline benchmarks use deterministic mock inference.
- Progressive Terraform applies follow ADR-026; destructive operations always
  require explicit approval.
