# ADR-009: Managed OpenTelemetry and CloudWatch observability

- Status: Accepted; amended by ADR-028
- Date: 2026-11-29

## Context

The AWS deployment should minimize self-hosted telemetry while preserving local
kind portability, explainability, and proactive incident signals.

## Decision

Use OpenTelemetry instrumentation and an AWS Distro for OpenTelemetry collector
in k3s. Export bounded logs to CloudWatch Logs, traces to the compatible managed
trace service when permitted, and exactly ten initial custom metric series to
the `AgentOps/Application` namespace.

Every series has exactly three dimensions: `Environment=learner-lab`,
`System=agentops`, and the fixed `Component` shown below. No dynamic identifier,
route, model, provider, document, query, trace, pod, or node dimension is allowed.

| Metric | Component | Unit | Publication | Alarm statistic |
| --- | --- | --- | --- | --- |
| `ApiRequestErrorRate` | `rag-api` | Percent | 60 seconds | Average |
| `ApiLatencyMs` | `rag-api` | Milliseconds | 60 seconds | p95 |
| `IngestionOldestJobAgeSeconds` | `ingestion-worker` | Seconds | 60 seconds | Maximum |
| `IngestionFailureRate` | `ingestion-worker` | Percent | 60 seconds | Average |
| `RagEmptyRetrievalRate` | `rag-api` | Percent | 60 seconds | Average |
| `RagCitationValidityRate` | `rag-api` | Percent | 60 seconds | Average |
| `ModelRequestErrorRate` | `model-gateway` | Percent | 60 seconds | Average |
| `ModelTimeToFirstTokenMs` | `model-gateway` | Milliseconds | 60 seconds | p95 |
| `K3sMemoryPressurePercent` | `k3s-cluster` | Percent | 60 seconds | Maximum |
| `K3sDiskUsagePercent` | `k3s-cluster` | Percent | 60 seconds | Maximum |

The two cluster metrics aggregate the maximum across the default node and the
optional worker, preserving one series each. AWS-native EC2, EBS, ALB, RDS,
Lambda, and SQS metrics do not consume this custom-series allocation.

## Consequences

- Critical application signals can meet a two-minute detection objective.
- Lower-priority detail remains in structured logs and traces.
- The series count is stable and budgetable.
- Per-route, per-model, per-node, and per-document analysis uses logs/traces,
  not CloudWatch metric dimensions.
- The local kind profile may use Prometheus for tests, but CloudWatch is the AWS
  system of record.
