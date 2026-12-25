# AgentOps observability stack

This directory deploys the local, self-hosted observability data plane. It does
not create cloud resources. Prometheus scrapes annotated application pods,
kube-state-metrics, cAdvisor and the OpenTelemetry gateway. Alertmanager sends
firing and resolved alerts to the authenticated AgentOps intake. The
OpenTelemetry collectors receive application traces, Kubernetes events and
container logs; Tempo stores traces and Loki stores logs. Grafana provisions
all three data sources and an AgentOps dashboard.

Apply the manifests in this order after replacing every `__...__` secret value:

1. `namespace-rbac.yaml`
2. `tempo.yaml` and `loki.yaml`
3. `otel.yaml`
4. `prometheus.yaml` and `alertmanager.yaml`
5. `grafana.yaml`

The storage in these manifests is deliberately ephemeral and appropriate only
for disposable kind/development clusters. Production storage, authentication,
TLS, NetworkPolicies and high availability remain a later gate.

## Onboard a workload

Add it to `config/workloads.example.json` or a separate registry selected with
`AGENTOPS_WORKLOAD_CONFIG`. The application must expose real metrics and send
OTLP telemetry; AgentOps does not manufacture missing series. Add
`agentops.io/monitoring=enabled` to the workload and pod-template labels. Add
Prometheus scrape annotations only when the pod exposes a Prometheus endpoint.
Keep `remediation_enabled` false until the namespace, Deployment and policy are
explicitly authorized.

The alert expressions use the opt-in labels exported by kube-state-metrics;
there is no hardcoded target namespace list. Service-level PromQL available to
the investigation agent comes only from the workload registry, preventing the
model from issuing arbitrary queries.
