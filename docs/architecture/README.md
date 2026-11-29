# AgentOps Architecture Records

This directory contains the architectural foundation for AgentOps.

| ADR | Decision | Status |
| --- | --- | --- |
| [ADR-001](adrs/ADR-001-modular-monolith.md) | Modular monolith with process separation | Accepted |
| [ADR-002](adrs/ADR-002-consolidated-postgresql.md) | Consolidated PostgreSQL and pgvector data plane | Accepted; amended by ADR-008 |
| [ADR-003](adrs/ADR-003-kind-local-kubernetes.md) | kind as the local Kubernetes reference | Accepted |
| [ADR-004](adrs/ADR-004-durable-ingestion-jobs.md) | PostgreSQL-leased ingestion jobs | Accepted |
| [ADR-005](adrs/ADR-005-streaming-query-contract.md) | HTTP streaming query contract | Accepted |
| [ADR-006](adrs/ADR-006-hybrid-retrieval-grounding.md) | Hybrid retrieval and grounded-answer contract | Accepted |
| [ADR-007](adrs/ADR-007-aws-single-node-k3s.md) | AWS k3s topology and cost boundary | Accepted |
| [ADR-008](adrs/ADR-008-s3-document-evidence-storage.md) | S3 document and evidence storage | Accepted |
| [ADR-009](adrs/ADR-009-managed-observability.md) | Managed OpenTelemetry and CloudWatch observability | Accepted |
| [ADR-010](adrs/ADR-010-proactive-detection-delivery.md) | Proactive detection and idempotent incident delivery | Accepted |
| [ADR-011](adrs/ADR-011-agent-aws-security-boundary.md) | Agent and AWS authority boundary | Accepted |
| [ADR-012](adrs/ADR-012-deterministic-incident-orchestration.md) | Deterministic incident orchestration | Accepted |
| [ADR-013](adrs/ADR-013-evidence-driven-rca-tools.md) | Evidence-driven root-cause analysis tools | Accepted |
| [ADR-014](adrs/ADR-014-verified-incident-memory.md) | Verified incident memory | Accepted |
| [ADR-015](adrs/ADR-015-remediation-approval-verification.md) | Remediation approval and verification | Accepted |
| [ADR-016](adrs/ADR-016-hybrid-chaos-injection.md) | Hybrid chaos injection | Accepted |
| [ADR-017](adrs/ADR-017-chaos-safety-lifecycle.md) | Chaos safety and cleanup lifecycle | Accepted |
| [ADR-018](adrs/ADR-018-blinded-chaos-evaluation.md) | Blinded chaos and self-healing evaluation | Accepted |
| [ADR-019](adrs/ADR-019-recovery-objectives.md) | Recovery objectives and distributed resilience | Accepted |
| [ADR-020](adrs/ADR-020-manifest-driven-benchmarking.md) | Manifest-driven benchmark architecture | Accepted |
| [ADR-021](adrs/ADR-021-evaluation-gates.md) | Evaluation conditions and release gates | Accepted |
| [ADR-022](adrs/ADR-022-benchmark-cost-validity.md) | Benchmark cost and validity controls | Accepted |
| [ADR-023](adrs/ADR-023-openrouter-model-routing.md) | Governed OpenRouter model routing | Accepted; amended by ADR-025 |
| [ADR-024](adrs/ADR-024-mvp-scope-freeze.md) | MVP scope freeze and change control | Accepted |
| [ADR-025](adrs/ADR-025-zero-external-inference-budget.md) | Zero external inference budget | Accepted |
| [ADR-026](adrs/ADR-026-aws-first-incremental-delivery.md) | AWS-first incremental delivery | Accepted |

The frozen MVP is defined in [MVP scope](mvp-scope.md). Delivery order and
phase exit gates are defined in the [implementation plan](implementation-plan.md).

ADR-026 and the implementation plan govern incremental provisioning. They do
not authorize destructive operations or modification of existing lab resources.
