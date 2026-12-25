# Kubernetes deployment profiles

Use `gate2-rag-workload.yaml` for the monitored RAG workload and
`gate2-control-plane.yaml` for AgentOps. They intentionally use different
namespaces and service accounts. Apply the observability manifests separately
from `deploy/observability`.

Both Gate 2 manifests contain explicit placeholder values and are not safe to
apply until those placeholders are replaced through a secret-management
workflow. The RAG profile expects PostgreSQL and the object broker to be
available at the configured addresses. The control plane uses the same durable
PostgreSQL database but exposes no document or query routes. The workload API
exposes no incident, chaos, approval or monitoring-control routes.

`phase1.yaml` is retained only for backward-compatible k3s acceptance and the
historical combined deployment. Do not deploy it together with the Gate 2
profiles.

For every additional monitored namespace, create a namespace-scoped Role and
RoleBinding equivalent to `agentops-opted-in-access`, add the workload to the
registry, and apply the `agentops.io/monitoring=enabled` label to the controller
and pod template. Keep remediation disabled until the namespace and action are
independently authorized.
