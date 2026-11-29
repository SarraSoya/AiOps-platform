# AgentOps MVP Scope (Frozen)

- Version: 1.2
- Frozen: 2026-11-29
- Authority: ADR-024, amended by ADR-025, ADR-027, and ADR-028

## Product outcome

Demonstrate, reproducibly and within the Learner Lab budget, that AgentOps can
observe a grounded RAG application, detect controlled failures, build an
evidence-backed diagnosis, propose a bounded remediation, execute only an
authorized action, verify recovery, and retain only verified incident memory.

## Included in the MVP

### Target application

- React document upload, collection status, grounded question/answer, citations,
  and incident/health views.
- FastAPI modular monolith deployed in API and ingestion-worker process modes.
- PostgreSQL 16 with pgvector for metadata, leased ingestion jobs, chunks,
  vectors, incidents, workflow state, approvals, and verified memory.
- S3 for source documents, backups, evidence bundles, and benchmark artifacts.
- Hybrid lexical/vector retrieval, grounded-answer contract, and HTTP streaming.
- Local CPU embeddings with a pinned model; remote generation only through the
  model gateway.

### Platform and AWS deployment

- Terraform-managed default VPC usage, security groups, one `t3.large` k3s node,
  encrypted gp3 EBS, S3, ECR, CloudWatch, EventBridge, Lambda, and SQS.
- Optional `t3.medium` worker for bounded failover experiments.
- Conditional private Single-AZ RDS PostgreSQL `db.t4g.small` with 20 GiB gp2;
  dedicated encrypted gp3 EBS PostgreSQL is the approved fallback.
- Optional ALB only after TLS hostname/certificate prerequisites are satisfied.
- cloud-init bootstrap, Kubernetes manifests/Helm, and documented start, stop,
  backup, restore, deploy, and cleanup operations.
- kind remains the local Kubernetes reference, but heavy services are not
  required to stay running on the developer machine.

### Observability and proactive detection

- OpenTelemetry instrumentation and CloudWatch logs/traces/metrics.
- The ten fixed low-cardinality custom metric series in ADR-009.
- One-minute critical alarms for the two-minute detection objective; five-minute
  forecasting and slower cost checks.
- EventBridge-to-SQS incident delivery with transactional, idempotent persistence
  before acknowledgement.
- Maintenance windows, chaos annotations, cooldowns, and uncontaminated baseline
  enforcement.

### AgentOps control plane

- One PostgreSQL-checkpointed LangGraph workflow inside the modular monolith,
  with specialized Investigation and Remediation agents, bounded reasoning,
  typed read-only tools, evidence scoring, and explainable timelines.
- Verified incident memory using PostgreSQL/pgvector and immutable S3 evidence.
- Risk levels R0-R3, human approval for R2, R3 forbidden, and one MVP R1
  self-heal: recreate one unhealthy stateless application pod within bounds.
- Three healthy one-minute verification windows, rollback, circuit breakers,
  audit ledger, and manual escalation on uncertainty.
- AWS access only through the non-agent broker and the allowlists in ADR-011.
- Optional Langfuse Cloud free-tier traces for sanitized LLM, retrieval, agent
  handoff, tool, guardrail, authorization, execution, and verification
  provenance. Langfuse is never an execution dependency.

### Model gateway

- `mock`, `auto_free`, `free`, and `fixed_free` modes from ADR-023/ADR-025.
- `openrouter/auto` restricted to an exact validated free-only pool with hard
  zero-price ceilings; validated `openrouter/free` is the fallback.
- A strict $0 external inference budget, zero-price assertions, model/provider
  allowlists, rate limits, timeouts, and circuit breakers.
- Actual model/provider, routing policy, latency, token usage, and cost recording.
- Controlled error or bounded postponement when free inference is unavailable;
  no paid fallback and no LLM authority over remediation.

### Chaos and evaluation

- Application-native latency, error, memory-pressure, ingestion, model, and RAG
  quality faults plus minimal Chaos Mesh pod/network experiments.
- One approved, time-bounded experiment at a time, maximum five minutes,
  automatic cleanup, host watchdog, and blinded ground truth.
- Manifest-driven replay, kind, and manually approved AWS benchmark levels.
- Twelve representative scenarios and the safety, performance, integrity, and
  cost gates in ADRs 018-022.

## Explicitly deferred

- EKS, NAT Gateway, GPU instances, Bedrock, multi-region deployment, a three-node
  control plane, and production-grade high availability.
- Always-on ALB, public database or Kubernetes API, managed Prometheus/Grafana,
  and redundant observability stacks.
- Multi-agent swarms, LLM supervisors, recursive delegation, unrestricted agent
  collaboration, autonomous AWS changes, arbitrary shell tools, or
  general-purpose Kubernetes/AWS credentials.
- RDS/node destructive chaos, AWS FIS, data corruption, uncontrolled load tests,
  and simultaneous experiments.
- Model fine-tuning, a custom model router, every paid inference route, automatic
  paid fallback, and routing quality claims without benchmark evidence.
- Broad remediation catalogs, cross-region disaster recovery, multi-tenancy,
  enterprise SSO, and production compliance certification.

## MVP acceptance conditions

The MVP is complete only when:

1. A clean environment can reproduce local tests and an approved AWS deployment
   from versioned configuration without committed secrets.
2. Upload, ingestion, retrieval, streaming answer, and citations work end to end.
3. Each of the ten metric series and the incident queue path is observable, and
   a critical injected fault is persisted as an incident within two minutes.
4. At least one controlled two-agent scenario completes detection,
   evidence-backed RCA, bounded R1 recovery, three-window verification, and
   verified-memory publication with crash-safe LangGraph checkpoints.
5. R2 remains approval-gated, R3 is rejected, duplicate events/actions are safe,
   and uncertainty escalates instead of inventing evidence.
6. Chaos deadlines and independent cleanup work after a controller/pod failure.
7. Benchmark manifests capture actual model and cost metadata and pass the
   integrity gates; automated/offline results use deterministic mocks and real
   AI-quality runs use only validated free models.
8. The prospective AWS ledger stays below the $36 benchmark-start threshold and
   planned cumulative AWS spend remains below $40, leaving $10 reserved.
9. External inference spend is exactly $0, every real-model request has hard
   zero-price ceilings, and free-quota exhaustion cannot trigger paid fallback.
10. Backup and restore are demonstrated, and parked resources/costs are reported.
11. Langfuse export is sanitized, bounded, free-tier only, disabled in automated
    tests, and non-blocking when unavailable.
