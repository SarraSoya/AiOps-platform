# AgentOps

AgentOps is a proactive observability and self-healing platform for a grounded
RAG application. The accepted architecture, frozen MVP, and delivery gates are
in [`docs/architecture`](docs/architecture/README.md).

## Current phase

Phase 1 is complete. The AWS RAG vertical slice passed its deployed acceptance
gates and its EC2 node is stopped. The private versioned S3 bucket and 50 GiB of
encrypted gp3 storage are retained for the next approved phase. See the
[Phase 1 report](docs/implementation/phase-1-report.md).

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
