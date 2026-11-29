# Phase 1 completion report

- Completed: 2026-11-29
- Strategy: AWS-first incremental delivery under ADR-026
- Region: `us-east-1`
- Final compute state: stopped
- External inference cost: `$0.00`
- Phase cost ceiling: `$5.00`

## Delivered

- Terraform-managed project foundation using the default VPC as a read-only
  data source: one `t3.large` k3s node, a project-only security group, a 30 GiB
  encrypted gp3 root disk, a 20 GiB encrypted gp3 PostgreSQL disk, and a private
  versioned/encrypted S3 bucket.
- FastAPI modular monolith in API and PostgreSQL-leased ingestion-worker modes.
- A host-networked, key-allowlisted S3 broker that is the only pod able to use
  the node role. Ordinary pods cannot obtain IMDS credentials because IMDSv2 is
  required and the response hop limit is one.
- PostgreSQL 16/pgvector schema, immutable S3 version references, idempotent
  uploads, bounded retries, expired-lease recovery, deterministic chunking, a
  pinned 384-dimension local CPU embedding model, full-text/vector reciprocal
  rank fusion, query audit records, citation validation, and SSE answers.
- React upload, live ingestion status, streamed answer, citation, and health UI.
- Deterministic deployment bundles, in-cluster integration tests, public HTTP
  acceptance tooling, evidence upload, and automatic shutdown guards.

## Security and infrastructure evidence

- The initial preflight found no existing EC2, EBS, S3, ECR, RDS, or SQS project
  resources. Shared academic Lambda, EventBridge, and CloudWatch resources were
  discovery-only and were not imported or changed.
- The reviewed initial plan contained 11 creates, 0 changes, and 0 destroys.
- A Learner Lab SCP denied the AWS provider's bucket object-lock read after
  bucket creation. The project bucket was reconciled non-destructively through
  the AWS Cloud Control provider; no bucket was deleted or recreated.
- The final pre-stop Terraform plan reported **No changes**.
- S3 blocks all public access, requires TLS, uses AES-256 server-side encryption,
  and has versioning plus short evidence/deployment lifecycle rules.
- HTTP ingress remained restricted to the current operator `/32`; SSH,
  PostgreSQL, and the Kubernetes API were never opened publicly.
- The node used Standard CPU credits, encrypted baseline gp3, IMDSv2, no Elastic
  IP, and a cost shutdown timer. A two-hour fallback timer protected the repair
  session before the normal guard was installed.

## Verification

### Local/offline

- Repository, link, credential-ignore, secret, and `$0` inference checks passed.
- Terraform formatting and validation passed with locked AWS/AWSCC providers.
- Fourteen offline unit/policy tests passed.
- The Terraform plan allowlist rejected changes outside the Phase 1 resource
  types and verified no forbidden NAT, EKS, ALB, RDS, or ECR resource.

### Deployed AWS

Seven in-cluster tests passed against the real PostgreSQL/pgvector deployment:

1. expired ingestion lease recovery;
2. document idempotency;
3. query audit JSON citations with exactly zero external cost;
4. deterministic normalized embeddings;
5. chunk overlap behavior;
6. accepted supplied citations; and
7. rejection of citations outside supplied context.

The internal-node and external-operator acceptance runs both proved:

- real HTTP upload through FastAPI;
- private versioned S3 persistence through the bounded broker;
- asynchronous leased ingestion to PostgreSQL/pgvector;
- a ready document state;
- idempotent duplicate upload returning the same document;
- hybrid retrieval of the uploaded source;
- SSE token streaming;
- structured citations to the retrieved source;
- deterministic mock generation; and
- recorded external inference cost of `$0`.

The deployed React index was also retrieved through the public operator-only
HTTP path. Evidence is stored under the private versioned prefix:

```text
s3://agentops-phase1-<account>-us-east-1/phase1-evidence/
  dfd557371baf46f564c465166888d4a869fe60417dec7d216ecfb8a27a5c16d9/
```

It contains the final acceptance JSON, integration log, pod/resource inventory,
image inventory, and cost-guard evidence. Generated evidence and Terraform state
remain ignored and uncommitted.

## Blocking issues fixed

- Replaced the bucket base resource with AWS Cloud Control after the lab SCP
  denied `GetBucketObjectLockConfiguration` to the standard provider.
- Removed an invalid Amazon Linux `awscli2` package install; AWS CLI v2 is already
  present on the selected AMI.
- Corrected the query-audit JSON cast so citation arrays, not answer text, are
  stored as JSONB.
- Eliminated mutable-tag cache ambiguity during the repair by inspecting the
  image content and deploying a verified immutable bundle-derived image tag.
- Moved the normal automatic-stop timer to the start of bootstrap so failures
  before acceptance remain cost bounded.

## Cost and parked state

Cost Explorer still returned no posted month-to-date charge at the final read,
which is treated as delayed metering rather than zero usage. Directly observed
active runtime was below one hour; the conservative compute/public-IP estimate
is below `$0.09`. The Phase 1 total remains below its `$5` ceiling.

The stopped instance has no compute or public IPv4 charge. Retained encrypted
gp3 storage is approximately `$4/month`; the small S3 footprint adds cents. No
Elastic IP, RDS, ALB, NAT Gateway, EKS, ECR repository, or snapshot was created.

## Git checkpoints

- `cbf2676` — Phase 0 foundation.
- `06fa319` — initial AWS-first Phase 1 implementation.
- The commit containing this report is the Phase 1 completion checkpoint.

Phase 1 is complete. Work stops here pending explicit approval to begin Phase 2.
