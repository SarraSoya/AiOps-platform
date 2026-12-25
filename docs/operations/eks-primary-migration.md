# Primary EKS migration and rollback

## Current authority and deployment gate

The live database and traffic still reside on k3s. EKS is the new primary architecture target, not an accepted runtime deployment. The user authorized proceeding without waiting for price/balance approval and confirmed Groq Free billing. There is no automatic shutdown or eight-hour teardown. Retirement of the old environment still needs explicit approval after acceptance.

The eight-resource staging plan from commit 2ab4eb3 is obsolete. Do not apply it. The new Terraform root is `infra/eks`, with independent state, a private `agentops-primary` cluster, two zonal t3.xlarge managed workers, fourteen-day control-plane logs, deletion protection, Pod Identity associations and EBS CSI. Kubernetes manifests live in `deploy/helm/agentops`.

On 2026-12-26, all 25 account roles were inspected: none trusted `pods.eks.amazonaws.com`. IAM simulation returned implicitDeny with missing context for creating/updating roles, and policy inspection returned an explicit AccessDenied. Thus role-management permission is not established; do not treat it as proven allowed or change shared lab role trust. The new Terraform root requires existing administrator-approved storage and broker role ARNs. Their absence blocks a complete primary plan/deployment. This is independent of browser access.

Required identities:

- EBS CSI: pod principal, namespace kube-system, service account ebs-csi-controller-sa; AmazonEBSCSIDriverPolicy or equivalent scoped policy.
- Broker: pod principal, namespace target-app, service account agentops-broker; S3 GetObject/GetObjectVersion/PutObject on the existing documents prefix, bucket health access, SQS ReceiveMessage/DeleteMessage/GetQueueAttributes on the accepted queue, CloudWatch PutMetricData restricted to AgentOps/Application and necessary read APIs. The optional infrastructure-status endpoint may report unavailable for ungranted read APIs.
- Both trusts must include sts:AssumeRole and sts:TagSession. Restrict session tags to the primary cluster, namespace and service account. The node role must allow eks-auth:AssumeRoleForPodIdentity (verify its existing worker policy).

Once the approved identities exist, use the voclabs CloudShell, set their ARNs as `TF_VAR_ebs_csi_role_arn` and `TF_VAR_broker_role_arn`, then run:

```bash
git fetch origin feature/eks-staging-gate-validation
git pull --ff-only origin feature/eks-staging-gate-validation
bash infra/eks/lab-plan.sh
cat artifacts/primary-review/plan.txt
cat artifacts/primary-review/plan.sha256
```

Review the exact plan, including permissions and resources. The user's later deploy instruction authorizes proceeding in scope, but does not establish missing IAM capabilities. Apply only the reviewed primary.plan, never regenerate a different plan during apply. Keep state and plan files private in durable storage. No old-state import or k3s mutation is part of this apply.

## Backup evidence and preservation

An encrypted S3 backup was created at `backups/postgres/20261225T234424Z/database.sql.gz` in the existing document/evidence bucket. SHA-256: `08d878400604fbd6b440e3327bf87c446df85b5a23c410516a7451ab8932dfab`. A separate `agentops_migration_verify_20261225` database was restored with ON_ERROR_STOP enabled. Both source and verification database reported PostgreSQL 16.16, schema version 10, one document, one chunk/embedding and zero verified-memory rows. pgvector is 0.8.7. This verifies restoration and those row counts, not full migration acceptance or a point-in-time cutover backup. The verification database is retained and contains a copy of the data; it is not used by applications.

Before final migration, create another backup after fencing writes. Use `deploy/aws/backup-postgres.sh` from the current source revision: it tests decompression, restores into a dedicated verification DB and records schema/document counts before uploading to S3. Export configuration and secret names privately, never secret values into Git, job logs, SSM command text or Terraform. Record source deployment image digests and replica counts, database version/extensions, all table row counts, chunk/verified-memory embedding checksums and document S3 version IDs. Copy all database schemas, including LangGraph checkpoints, migrations, document metadata, chunks, ingestion jobs and verified memory. Do not re-embed or regenerate IDs.

Keep original S3 document objects/version IDs and queues under the old Terraform state during overlap. Retiring the old EC2 instance must not destroy the shared bucket/queues. Create a separate validation queue before starting EKS incident consumers in rehearsal; do not attach both systems to the production event queue.

## Private installation and release

The `Package primary EKS release` workflow builds backend and React images, records immutable digests and packages the application chart plus CloudNativePG operator chart 0.30.0. It does not receive AWS credentials or deploy from a public runner. Transfer this non-secret bundle to the approved private installer. Public CloudShell cannot reach the private API; VPC CloudShell in a public subnet also lacks public internet access without a private egress path. Package dependencies before entering that environment. Do not transfer voclabs session credentials to the k3s host.

Use a dedicated kubeconfig and verify its API endpoint against `aws eks describe-cluster --name agentops-primary`. Confirm all nodes are Ready and span both zones. Install the Pod Identity agent and EBS CSI from Terraform; prove an encrypted PVC can be provisioned, attached, written and reattached before installing data services.

Create namespaces target-app, agentops and observability. Bootstrap only newly absent secrets: PostgreSQL owner credentials, DATABASE_URL with the new endpoint, Grafana admin credentials, the matching Alertmanager webhook token and trusted-gateway token. Keep credentials in a private secret store and inject via stdin or protected files. `inference-provider` must exist in target-app and agentops with GROQ_API_KEY, OPENROUTER_API_KEY and GROQ_FREE_TIER_CONFIRMED=true. Read the local `.env.openrouter` securely; do not copy keys into Terraform or a Helm values file. Existing images use envFrom, so restart consumers after a deliberate secret rotation.

Install CloudNativePG 0.30.0 first. The database image must be a verified digest compatible with its operator and PostgreSQL 16/pgvector 0.8.7; no unverified image tag is supplied. Enable `postgres.enabled` only after checking that image. The chart creates two zonally separated instances with retained 20 GiB gp3 volumes. Its default asynchronous replication can lose recent transactions during failover; measure lag/RPO, and configure synchronous durability only after testing the availability tradeoff of two replicas. Do not call this zero-data-loss HA.

Restore the rehearsal backup into the new primary, verify all data counts/checksums/extensions/checkpoints, then run reviewed migrations separately. The existing source is version 10; newer application images include later migrations, so schema compatibility must pass before traffic. Update DATABASE_URL in both application namespaces. Keep the same embedding model/dimension and versioned document bucket. The chart defaults to applications=false, consumers off and maintenance mode on. Render with immutable image references and verify the workload registry targets the new environment. Complete a server-side dry run before Helm upgrade with --atomic --wait.

The primary chart includes React routing to separate workload and control APIs, FastAPI, ingestion, incident intake, LangGraph orchestration, a two-replica stateless AWS broker, PostgreSQL CR and the complete telemetry stack. Worker readiness probes check their metrics listener; these do not prove database/queue health, which must be tested independently. Chaos controller migration is deliberately not enabled: the old controller uses host paths and must not target the old host from EKS.

## Acceptance and cutover

1. Prove requests across both API/web replicas; upload/retrieve a synthetic document, verify embeddings and citations, real Groq provenance and exact-zero policy. Gateway smoke results alone do not prove ingestion/retrieval or specialized-agent execution.
2. In isolated EKS namespaces/database/queue, prove dynamic evidence-tool selection, both agents, persisted LangGraph checkpoints and restart/resume behavior. Prevent any consumer from acknowledging production SQS messages during rehearsal.
3. Trigger a synthetic alert and trace its Alertmanager delivery, incident intake, Kubernetes evidence, correlated logs and distributed trace. Check Grafana dashboards and persistent data after pod restart.
4. Use blinded scenarios in a separate test database. Record injected/observed/recovered timestamps, MTTD/MTTR, independently scored root-cause accuracy, remediation outcome, model latency/tokens, and failure samples. Keep injector ground truth unavailable to agents.
5. Delete only test pods, then drain/replace one EKS worker with a verified context and recovery budget. Observe actual AZ placement, serving replicas, PDB behavior, PostgreSQL failover/lag, checkpoint recovery, queue redelivery and EBS reattachment. Stop the experiment on data inconsistency or loss of recovery capacity. Do not run node faults against the retained k3s host.
6. Export acceptance evidence and reconcile data. Freeze uploads, query writes, configuration mutations, ingestion, intake, orchestration and chaos on k3s; wait for in-flight work/leases. Preserve exact replica counts for rollback. Take the final backup and manifest, restore and verify EKS, then move the approved ingress/DNS endpoint. Current source ingress is node-local: DNS/provider/TLS details and the replacement entry point are not yet inventoried, so traffic cutover is not automated.
7. Enable consumers on only one environment. Release the write fence once the new endpoints and dependencies pass checks. Monitor real traffic before requesting approval to retire k3s. Do not destroy the shared S3/SQS resources or discard rollback backups.

## Rollback

Before EKS accepts writes: keep/fence EKS consumers, route back to k3s, restore its recorded replica counts, and resume its writers. No reverse database restore is needed if the source remained authoritative.

After EKS accepts writes: fence both sides; back up and restore-verify EKS; reconcile documents/S3 versions, queue receipts, jobs, checkpoints and all database writes into a separate rollback restore. Verify schema compatibility with the old image. Resume k3s only after reconciliation and approval of any unavoidable RPO. Never simply switch traffic to a stale database. Preserve both snapshots and all evidence.

## Recurring cost and limitations

Planning estimate for 730 hours: EKS $73; two t3.xlarge Linux nodes at $0.167/hour each $243.82; two IPv4 addresses $7.30; 80 GiB encrypted gp3 node disks $6.40; 107 GiB gp3 database/telemetry storage $8.56. Base total approximately **$339.08/month ($11.15/day)**. This excludes CPU credits, logging, traffic, backup/S3/SQS requests, an ingress load balancer/TLS/DNS, operator installation overhead and administration EC2. Existing EC2 and disks add roughly $68.61/month during overlap (t3.large, one IPv4, 50 GiB gp3). Recalculate from the final plan and actual volume sizes. No remaining-budget or lifetime affordability claim is made: AWS Budgets returned no configured budgets and the user waived waiting for the course balance.

Sources: [EKS](https://aws.amazon.com/eks/pricing/), [EC2 T3](https://aws.amazon.com/ec2/instance-types/t3/), [EBS](https://aws.amazon.com/ebs/pricing/), [IPv4](https://aws.amazon.com/vpc/pricing/). Learner Lab expiration/session restrictions still apply. No application endpoint has been moved and no EKS HA, autonomous remediation or complete migration claim is made.

Telemetry storage is persistent but its backends remain single-instance/zonal; a zone outage can make those volumes unavailable. Establish scheduled off-cluster database backups and successful recovery before migration acceptance; the current one-time backup does not replace this requirement. Pin and test the database image, ingress path and operator privileges before deployment. Retirement requires a separately reviewed resource-specific plan that retains shared data resources and backups; no automatic retirement job is installed.
