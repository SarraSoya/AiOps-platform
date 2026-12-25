# Groq and EKS staging review — 2026-12-26

Status: implementation and preflight only. No EKS apply or staging deployment has occurred.

## Observed evidence

- Fetched `feature/eks-staging-gate-validation`; its starting head was `938f7d7`.
- Read-only Groq model discovery authenticated successfully. Both `openai/gpt-oss-20b` and `openai/gpt-oss-120b` were present. This verifies catalog access, not inference or billing tier.
- Normalized the local ignored credential variable from `Groq_key` to `GROQ_API_KEY`; no values were displayed or committed.
- AWS STS identified the current local temporary session as `voclabs`. Read-only IAM simulations allowed PassRole on the existing Learner Lab EKS cluster and node roles, plus CreateCluster, CreateNodegroup, CreateAccessEntry, AssociateAccessPolicy, AuthorizeSecurityGroupIngress and CreateLogGroup. Simulation does not guarantee runtime authorization or resource availability.
- EKS inventory returned no clusters. Version 1.36 was in STANDARD_SUPPORT.
- Existing VPC subnets in us-east-1a and us-east-1b have automatic public IPv4 assignment and over 4,000 free addresses each.
- SSM read-only Kubernetes inventory found one Ready k3s node. Existing deployments: rag-api 2/2, rag-web 2/2; PostgreSQL, broker, ingestion worker, incident intake, orchestrator and chaos controller each 1/1. These are existing workloads, not the new deployment. No observability namespace workloads appeared in that inventory.
- Terraform initialized with AWS provider 6.75.0 and `terraform validate` passed. No Terraform plan was executed locally: the user requires CloudShell.
- Helm lint and both chart renders passed. Application render: 60 resources, no Secret objects, all six required observability deployments. Selected stateless workloads have two replicas, PDBs and preferred zone/host spread.
- Offline test suite: 74 passed. Repository credential and zero-cost policy checks passed. Shell syntax and Terraform formatting checks passed.

## Implementation

The gateway loads only allowlisted inference variables from the ignored `.env.openrouter`, preserving injected environment values. Automated tests cannot load local keys. Provider object representations suppress API keys. Groq is first in routing order only when `GROQ_FREE_TIER_CONFIRMED=true`; this is an operator attestation, not an API billing check. Verify the organization has Free billing before setting it and revoke it before a billing upgrade. OpenRouter retains explicit zero-price routing and settled-cost validation. Nonzero external budgets and mock runtime modes are rejected.

Strict structured output models are filtered against the live catalog. Groq structured RAG responses are buffered before feeding the existing answer parser, preserving citations and the response schema. Tool calls remain separate from structured response mode. Quota reset telemetry, bounded attempts, circuit breakers and explicit unavailable outcomes remain in use. The new credential scan includes Groq key patterns.

References: [Groq structured outputs](https://console.groq.com/docs/structured-outputs), [Groq rate limits](https://console.groq.com/docs/rate-limits).

## Proposed architecture and cost

Existing VPC and Learner Lab roles → private EKS 1.36 API → two zonal managed node groups, one t3.large per zone. Helm supplies RAG and agent control services plus Prometheus, Alertmanager, Grafana, OpenTelemetry, Loki and Tempo. Existing EC2/k3s remains separate. No new IAM roles, NAT gateways, load balancers or ECR repositories are enabled by the default Terraform configuration.

Expected initial Terraform additions: cluster, two node groups, log group, staging API ingress rule, two access entries, one access-policy association (eight resources). This is a source-based expectation, not a completed plan. Nodes also create managed EC2/EBS/network resources that are billed separately.

| Incremental resource | Planning rate |
| --- | ---: |
| EKS standard support | $0.10/hour |
| Two t3.large Linux nodes | 2 × $0.0835/hour |
| Two public IPv4 addresses | 2 × $0.005/hour |
| 40 GiB root storage, conservatively using gp2 pricing | $4/month, about $0.0055/hour |
| Base incremental total | about $0.283/hour, $2.26/8 hours, $206/730 hours |

Add CloudWatch logs, traffic, and any T3 surplus CPU-credit charges. Existing administration EC2/storage costs continue separately. Additional database, broker or durable telemetry storage has not been priced into this base. An eight-hour trial plus one hour for cleanup has a base estimate of $2.54 before those additions. This estimate is not a spending cap or approval.

Sources checked on this date: [EKS pricing](https://aws.amazon.com/eks/pricing/), [T3 pricing](https://aws.amazon.com/ec2/instance-types/t3/), [IPv4 pricing](https://aws.amazon.com/vpc/pricing/), [EBS pricing](https://aws.amazon.com/ebs/pricing/).

## Remaining deployment gates

1. Run `infra/staging/lab-plan.sh` in authorized CloudShell, inspect its saved plan and cost assumptions, then obtain user approval before apply.
2. Verify private Kubernetes API connectivity from a VPC-connected installer running as voclabs. Ordinary public CloudShell cannot directly reach this private endpoint. Do not transfer lab session credentials to EC2 or change the existing k3s kubeconfig.
3. Provision/configure a separate staging database and broker, run migrations and configure workload registry, runtime secrets and an immutable backend image. The chart's `applications` flag remains false until these dependencies are verified. No production database was reused.
4. Verify Groq Free billing before enabling real inference. Catalog presence alone cannot establish $0 billing. No inference requests were made during this review.
5. Complete readiness, alert, evidence, logs, traces, checkpoint and isolated chaos tests after deployment.

Rendered application/observability requests total 1540m CPU / 3328 MiB on two nodes, excluding kube-system. After one node fails: 1490m / 3232 MiB. With the capacity script's reserve, one t3.large has only 10m remaining CPU. These figures exclude the missing staging database/broker and do not prove failover capacity. Spread rules are preferences and must be checked against actual placement. Prometheus, Loki, Tempo, Grafana and Alertmanager currently have single replicas and ephemeral storage. Increasing API replicas does not establish full-platform HA.

No new endpoints exist. Planned internal names include `rag-api.target-app.svc:8080`, `agentops-api.agentops.svc:8080`, `grafana.observability.svc:3000`, `prometheus.observability.svc:9090`, `loki.observability.svc:3100`, `tempo.observability.svc:3200`, and `otel-gateway.observability.svc:4317`.

MTTD, MTTR, root-cause accuracy, remediation success, inference latency/token consumption, checkpoint recovery and pod/node failure recovery are **not measured**. No deployment, HA or autonomous remediation claim is made.

## Cleanup

No new AWS infrastructure was created in this review. After an approved deployment, stop staging chaos and remediation, export evidence, remove only the staging Helm release, then review a destroy plan made using the original staging state and voclabs session. Obtain deletion approval before executing it. Verify the existing EC2 instance, VPC, subnets, security group, lab roles and k3s data are excluded; inspect residual staging volumes, interfaces and logs. Keep state and saved plans private and outside Git. EKS charges continue until the cluster is deleted, even if workers are stopped.
