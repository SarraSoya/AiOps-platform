# Phases 8-9 deployed validation and handoff

- Completed: 2026-11-30
- AWS region: `us-east-1`
- Selected profile: single managed EC2 node, k3s, encrypted EBS PostgreSQL
- External inference cost: $0
- Final bundle SHA-256:
  `dedfe54a18a936692f5d7ffe067ac77673d20e2e84be1a093ee3c352869e7749`

## Acceptance evidence

- The deployed upload, durable ingestion, hybrid retrieval, citation, and
  streamed-answer contract passed through the real HTTP endpoint. Generation
  used the deterministic mock provider and reported `$0` external cost.
- All eight k3s deployments were ready. Database migrations reached version 6,
  and the deployed database/integration suite passed.
- PostgreSQL checkpoint restart/resume, R2 exact approval, duplicate-action
  protection, and verified memory passed. Live R1 incident
  `8b076258-fc47-491c-8bdd-0178263ca133` reached `RESOLVED` after three healthy
  verification windows.
- Signed chaos experiment `7cc24d8e-0ad2-489a-9c68-9b59b0d79412` expired while
  the primary cleanup controller was stopped. The independent host watchdog
  removed the lease; the restored controller recorded `COMPLETED` and
  `cleanup_verified=true`.
- Backup `20261130T113312Z` was restored under exact confirmation. Post-restore
  RAG acceptance passed and the live R1 incident and verified memory survived.
- Final backup `20261130T121814Z` was uploaded to private, encrypted, versioned
  S3 with SHA-256
  `a1e31e6ecc8d729965e0ff70170e54e8886311a322eaf1e60890f4a3f32c5521`.
- The final Terraform refresh reported **No changes**.

## Security and cost

- PostgreSQL and the Kubernetes API have no public ingress. HTTP ingress is
  restricted to the operator's single `/32`; S3 public access is blocked and
  TLS-only, with server-side encryption and versioning.
- The selected plan projects `$8.91` maximum and `$8.20/month` persistent cost,
  below the `$40` planned ceiling and leaving the required `$10` reserve.
- Cost Explorer reported an estimated net month-to-date amount effectively equal
  to `$0`; delayed lab billing remains possible. The fresh prospective ledger is
  therefore the binding start guard.
- Optional ECR, private worker, RDS, and ALB services were not provisioned.
  Langfuse remained disabled without user-supplied free-tier credentials.

## Parked state and limitations

The Terraform-managed EC2 instance was stopped after the final backup and
acceptance checks. The encrypted EBS volumes, private S3 evidence, SQS queues,
CloudWatch resources, and Lambda forecast function remain for a future demo.

This budget profile is intentionally single-node and not highly available.
Chaos Mesh resource templates are packaged, but the optional cluster extension
is not installed; live acceptance covered the bounded application fault path and
independent cleanup watchdog. See the [operating runbook](../operations/runbook.md)
for resume, backup, restore, and cleanup procedures.
