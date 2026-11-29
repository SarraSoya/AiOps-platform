# AgentOps

AgentOps is a proactive observability and self-healing platform for a grounded
RAG application. The accepted architecture, frozen MVP, and delivery gates are
in [`docs/architecture`](docs/architecture/README.md).

## Current phase

Phase 0 establishes governance and reproducibility. No AWS resources are
provisioned and automated checks never call an external inference provider.

## Local checks

```powershell
python tools/project_checks.py
python -m unittest discover -s tests -p "test_*.py"
```

The checks validate architecture links, the zero-external-inference policy,
secret hygiene, ignored local credentials, and committed configuration files.

## Security and cost invariants

- Never commit `.env.aws`, OpenRouter keys, Terraform state, plans, kubeconfigs,
  or generated evidence.
- External inference budget is exactly `$0`; see
  [ADR-025](docs/architecture/adrs/ADR-025-zero-external-inference-budget.md).
- Automated tests and offline benchmarks use deterministic mock inference.
- Terraform apply and destructive operations always require explicit approval.
