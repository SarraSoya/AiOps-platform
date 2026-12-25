# AgentOps production-readiness Gate 2 implementation report

## Outcome

Gate 1 now has executed database evidence and passes its concurrency, fencing,
recurrence and crash-recovery integration suite. Gate 2 materially implements
the observability and autonomous-investigation architecture, but it is not yet a
production-readiness pass. Three real local signals were independently detected
with measured MTTD; autonomous diagnosis could not be honestly scored because
the configured zero-cost provider had no validated compatible model, no local
model runner was available, and the disposable kind cluster could not pull its
node image because Docker Desktop could not resolve Docker Hub.

No AWS resources were provisioned or changed. No paid inference route was added.

## Architectural decisions

- The modular Python application remains intact. Gate 2 adds an incident-scoped
  tool registry and bounded agent loop instead of replacing the workflow.
- The investigation loop follows the live-tool pattern used by
  [HolmesGPT](https://github.com/HolmesGPT/holmesgpt): the model selects one
  independently callable read-only tool per round, receives immutable evidence
  identifiers, and must cite those identifiers in its final submission.
- Tool schemas and workload/runbook registration follow the deterministic
  enrichment boundary used by [Robusta](https://github.com/robusta-dev/robusta).
  Arbitrary PromQL, arbitrary log targets and arbitrary dependency destinations
  are not model inputs.
- Alert grouping, inhibition and resolved delivery are delegated to
  [Alertmanager](https://github.com/prometheus/alertmanager). AgentOps consumes an
  authenticated webhook instead of reimplementing alert routing.
- Missing metrics, traces, Kubernetes credentials, runbooks or memory are
  persisted as unavailable observations. They are never replaced with values.
  A conclusive diagnosis requires at least one available tool observation; an
  intake alert alone cannot prove root cause.
- Workload onboarding is configuration-driven. Monitoring and remediation are
  separate Boolean opt-ins, and remediation is currently rejected for any
  controller type other than Deployment.
- The Gate 2 deployment profile separates `agentops`, `observability` and
  `target-app` namespaces. The same backward-compatible ASGI application can run
  as `control`, `workload` or `combined`; role middleware removes control routes
  from the monitored workload and RAG routes from the control API.

## Implemented capabilities

### Real telemetry

- Prometheus RED metrics cover HTTP request count, status and latency; streaming
  query outcome; model outcomes and latency; ingestion count, backlog and oldest
  age; investigation tool outcomes and latency; diagnosis duration; and source
  event delivery lag.
- Logs are JSON structured and include OpenTelemetry trace/span IDs plus bounded
  incident, service, tool and outcome fields.
- FastAPI, HTTPX and psycopg are instrumented for OpenTelemetry. Non-ASGI workers
  initialize the same OTLP exporter, and workflow/tool observations create OTel
  spans even when Langfuse is disabled.
- The Kubernetes observability profile contains Prometheus, Alertmanager,
  kube-state-metrics, an OTel gateway, an OTel node-log DaemonSet, Tempo, Loki and
  Grafana provisioning. Prometheus obtains Kubernetes resource state and cAdvisor
  saturation metrics. The OTel gateway watches Kubernetes events; node collectors
  read container logs. Storage is explicitly ephemeral for disposable clusters.
- Eight production alert rules cover HTTP/stream error ratio, p95 latency,
  ingestion backlog, model failure, unavailable opted-in Deployments, restarts,
  CPU saturation and memory near limit. Kubernetes rules join on
  `agentops.io/monitoring=enabled`; they do not contain a target namespace list.

### Autonomous investigation

The registry exposes these read-only tools:

- onboarded Kubernetes resource discovery;
- workload rollout state, pod conditions, images and restart history;
- recent Kubernetes events;
- selector-validated, bounded pod logs;
- only registry-defined Prometheus SLI queries;
- Tempo trace search restricted to the registered service name;
- Deployment/StatefulSet/DaemonSet history and configuration annotations;
- registered HTTP, PostgreSQL, provider and Kubernetes EndpointSlice dependency
  health checks;
- bounded versioned runbook retrieval; and
- verified incident memory retrieval scoped by environment, component, model
  version and a configurable minimum similarity.

Each tool invocation records an argument hash, status, latency, error and evidence
row. Langfuse observations are correlated using deterministic incident trace IDs
and contain agent decisions, tool names, evidence IDs, provider/model metadata,
tokens, zero-cost records, latency and current budgets. Export failures do not
mask workflow failures.

### Workload independence and authorization

- `config/workloads.example.json` onboards the existing RAG API and ingestion
  worker without Python changes.
- `config/workloads.retail-example.json` shows the AWS Retail Store Sample UI as
  an independent, monitoring-only workload. It was not deployed in this run.
- Gate 2 control-plane and RAG manifests use different namespaces and service
  accounts. Target access is granted by a namespace-scoped RoleBinding, and the
  API identities do not receive Kubernetes mutation credentials.
- Alertmanager intake uses a constant-time Bearer-token check and fails closed
  when no 32-character secret is configured.
- Runtime validation rejects invalid budgets, non-zero external inference budget,
  malformed telemetry endpoints, short webhook secrets and invalid workload
  registries at startup.

## Changed files

Core additions:

- `apps/backend/agentops/instrumentation.py`
- `apps/backend/agentops/investigation_agent.py`
- `apps/backend/agentops/investigation_tools.py`
- `apps/backend/agentops/workloads.py`
- `apps/backend/migrations/011_production_safety.sql`
- `apps/backend/migrations/012_investigation_observability.sql`

Core integrations were made in configuration, database, intake, worker,
workflow, telemetry, policy, Kubernetes executor and API modules. Dependencies
were added to `apps/backend/requirements.txt`.

Configuration and deployment additions:

- `config/workloads.example.json`
- `config/workloads.retail-example.json`
- `deploy/kubernetes/gate2-control-plane.yaml`
- `deploy/kubernetes/gate2-rag-workload.yaml`
- `deploy/observability/namespace-rbac.yaml`
- `deploy/observability/prometheus.yaml`
- `deploy/observability/alertmanager.yaml`
- `deploy/observability/otel.yaml`
- `deploy/observability/tempo.yaml`
- `deploy/observability/loki.yaml`
- `deploy/observability/grafana.yaml`

Tests and operator guidance were added under `apps/backend/tests`,
`deploy/kubernetes`, `deploy/observability` and `docs/operations`.

## Actual validation results

| Validation | Executed result |
| --- | --- |
| Fresh PostgreSQL migration | Migrations 001-012 applied to `pgvector/pgvector:pg16` with `ON_ERROR_STOP=1`. |
| Database integration | 14/14 passed in the final rerun in 1.983 s. |
| Automated test discovery without DB | 69 passed; 14 DB tests explicitly skipped. |
| Python compilation | Passed. |
| Project governance/secrets/$0 checks | Passed. |
| Frontend production build | Passed with Vite 8.4.0. |
| JSON and YAML parsing | Passed for all repository configuration/manifests. |
| Kubernetes OpenAPI validation | kubeconform 0.8.0: 57 resources valid, 0 invalid, 0 errors, 0 skipped, against Kubernetes 1.36 schemas. |
| Prometheus validation | promtool 3.15.0: configuration syntax valid; all eight production alert rules valid. |
| Live scrape targets | RAG API and ingestion worker both reported `up` before fault injection. |

The disposable PostgreSQL and Prometheus containers were stopped after the run.
No kind cluster remained.

## Live incident measurements

Fault labels and expected causes were not placed in alert labels, tool prompts or
evidence. Short two-second alert holds were used only in the isolated validation
rules; they are not proposed production SLOs.

| Independently detected signal | Real observation | MTTD from injection to Prometheus `activeAt` | Diagnosis result |
| --- | --- | ---: | --- |
| Ingestion backlog | Worker queried PostgreSQL and emitted an oldest nonterminal job age of 602.451084 s. | 1.713 s | Not run: no validated zero-cost model. |
| Model-provider failure | A real grounded query retrieved one chunk, then returned `FREE_CAPACITY_UNAVAILABLE`; the failure counter increased. | 2.990 s | Inconclusive by construction: the required model path was unavailable. |
| RAG API unavailable | The running API process was stopped; Prometheus observed its real `up` series become 0. | 2.686 s | Not run: no validated zero-cost model and no Kubernetes evidence source. |

Diagnosis duration, diagnostic accuracy and diagnosis-evidence quality are
reported as **not measurable**, not zero and not successful. There were zero
completed autonomous diagnoses in this run. Detection evidence quality is
auditable (source metric, labels, observed value and timestamp), but it cannot be
substituted for cited RCA evidence.

## Remaining limitations

- Docker Desktop could not resolve `registry-1.docker.io`, so kind 0.33.0 could
  not pull its Kubernetes 1.37 node image. Server-side admission, RBAC behavior,
  Kubernetes events/logs/resource metrics and an unhealthy-pod investigation
  remain unexecuted.
- Alertmanager, Loki and Tempo images were not present locally and Docker Hub was
  unavailable. Their configurations passed YAML/Kubernetes schema checks, but
  real alert webhook delivery, log ingestion and trace search were not executed.
- The configured external zero-cost path returned no validated compatible model.
  Docker Model Runner was disabled and no local model was installed. No paid
  fallback was attempted.
- The control-plane orchestrator still combines read-only investigation and the
  narrow `recreate_pod` executor in one process identity. Policy, exact target
  hashes, opt-in labels, PDB and ownership checks constrain mutation, but a
  separate executor service identity remains the stronger next-gate boundary.
- The Gate 2 local manifests use ephemeral observability storage and placeholder
  secrets. They are development profiles, not HA production deployment.
- The Retail Store Sample configuration and runbook exist, but the workload was
  not deployed or validated because the Kubernetes cluster was unavailable.
- Database pooling, a dedicated migration Job, TLS/OIDC, durable observability
  storage, NetworkPolicies and SLI-based remediation verification remain open.

## Prerequisites for the next gate

1. Restore Docker registry DNS/proxy access, then create the disposable kind
   cluster and execute server-side dry runs plus RBAC `auth can-i` checks.
2. Make a zero-cost tool-capable model available, either through a validated free
   provider or an approved local model. Record its exact model/version and keep
   the external-cost ledger at zero.
3. Deploy the complete observability stack and verify real Alertmanager firing and
   resolved webhook deliveries, OTel trace-to-log correlation, Kubernetes event
   collection and Grafana queries.
4. Repeat three blinded incidents in Kubernetes, including an unhealthy pod, and
   record MTTD, diagnosis duration, cited evidence, contradicting evidence,
   top-1 diagnostic accuracy and inconclusive cases against evaluator-only truth.
5. Split mutation into a separately authenticated executor identity before
   enabling remediation beyond observe-only staging.
6. Add persistent storage, authentication/TLS, NetworkPolicies, migration Job,
   database pooling and CI kind smoke tests before considering the next
   production-readiness gate passed.
