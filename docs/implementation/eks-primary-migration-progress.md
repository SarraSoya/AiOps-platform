# Primary EKS migration evidence — 2026-12-26

The user replaced the temporary staging objective with primary EKS migration, then authorized deployment without waiting for budget calculations and confirmed Groq Free billing. No EKS apply or traffic cutover has occurred. No old infrastructure has been retired.

## Verified work

- New `infra/eks` configuration validates with Terraform/AWS provider 6.75.0. It has a private API, two zonal t3.xlarge managed groups, deletion protection, prevent_destroy, Pod Identity associations and EBS CSI. It has no timed teardown. The old eight-resource CloudShell plan is superseded and must not be applied.
- Primary Helm chart includes FastAPI, React, ingestion, incident intake, LangGraph, the AWS broker, optional CloudNativePG PostgreSQL/pgvector and all six telemetry components. Five telemetry backends use retained encrypted gp3 PVCs. Application consumers default off during rehearsal. No secrets are rendered.
- Primary review/release pipelines were added. Release packaging builds backend and frontend separately and records digests; AWS deployment stays on a private installer. Pipeline execution is separate from local validation.
- Database backup uploaded with SSE AES256, successfully restored into an isolated verification DB. Source and restored database: PostgreSQL 16.16, schema version 10, documents=1, chunks/embeddings=1, verified memory=0, vector extension=0.8.7. Full write-fenced final migration validation remains pending.
- Backup: `backups/postgres/20261225T234424Z/database.sql.gz`; SHA-256 `08d878400604fbd6b440e3327bf87c446df85b5a23c410516a7451ab8932dfab`. Source k3s data was not overwritten.
- The S3 object was downloaded for checksum verification: 13,829 bytes, AES256 server-side encryption, SHA-256 matched. Local verification completed with 75 offline tests passing and a 76-resource primary chart render passing structural checks (including the PostgreSQL CR with a clearly synthetic review image digest, not a deployable database image).

## Real Groq gateway probes

All successful probes used `openai/gpt-oss-20b` and Groq only, with no fallback. Inputs were synthetic, not production documents. These prove provider contracts, not full RAG ingestion/retrieval, specialized-agent workflow completion or remediation execution.

| Probe | Result | Latency | Input tokens | Output tokens |
| --- | --- | ---: | ---: | ---: |
| Grounded RAG schema/citation parser | Passed | 1054 ms | 319 | 131 |
| Investigation task tool-call contract | Passed | 1671 ms | 141 | 46 |
| Remediation task tool-call contract | Passed | 546 ms | 141 | 48 |

The initial RAG probe failed because Groq rejects JSON Schema uniqueItems. The adapter now removes that unsupported keyword only for the grounded-answer contract, whose local parser explicitly rejects duplicate citations. The caller's schema is not mutated. Regression tests cover translation and duplicate rejection. Groq Free billing was confirmed by the user, not established by a billing API response.

## Deployment blocker and pending evidence

Read-only inspection covered all 25 IAM roles: no role trusts pods.eks.amazonaws.com. The existing lab cluster/node roles remain unchanged. Simulations did not establish CreateRole/UpdateAssumeRolePolicy permission; policy inspection returned AccessDenied. Approved storage and broker Pod Identity roles are therefore missing. The primary configuration requires them before a usable plan/apply. No temporary administrator credentials are injected into pods. This is a workload identity prerequisite, not solely a browser limitation.

The course credit balance is unknown; AWS Budgets returned no budgets. The user waived waiting for the balance. Recurring base estimate is approximately $339/month plus variable services and retained administration infrastructure; see the migration runbook for quantities and exclusions.

No actual EKS plan, pod readiness, node failover, database failover, alert delivery, checkpoint recovery, distributed trace, MTTD/MTTR, remediation success or traffic-cutover result is claimed. The database image digest, private installer route, ingress/TLS endpoint, off-cluster backup schedule and isolated chaos deployment remain acceptance prerequisites. Persistent single-instance telemetry does not provide full telemetry HA.

See [migration and rollback](../operations/eks-primary-migration.md) and [ADR-030](../architecture/adrs/ADR-030-eks-primary-migration.md).
