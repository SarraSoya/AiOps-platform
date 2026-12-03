# AgentOps MVP operating runbook

## Safety boundaries

- Operate only resources tagged `Project=AgentOps` and represented in this
  repository's Terraform state. Existing academic lab resources are read-only.
- Keep the default `ebs_pgvector` profile unless a reviewed plan proves the
  conditional RDS permissions and cost. ECR, worker, RDS, and ALB default off.
- Never start an AWS benchmark if projected cumulative spend is at or above
  $36. The approved planned maximum is $40, leaving $10 of the $50 budget.
- External inference cost must remain exactly $0. Automated tests use `mock`;
  there is no paid fallback.

## Validate and deploy

1. Activate the Learner Lab and refresh ignored `.env.aws` credentials.
2. Run the read-only inventory:
   `python tools/with_aws_env.py -- python tools/aws_readonly_inventory.py`.
3. Run `terraform -chdir=infra/terraform fmt -check` and
   `terraform -chdir=infra/terraform validate`.
4. Build the deterministic bundle with `python tools/build_phase1_bundle.py`.
5. Install or rotate the OpenRouter key without placing it in a command-line
   argument: set `OPENROUTER_API_KEY` only in the current process (or use the
   script's hidden prompt), then run
   `python tools/install_openrouter_secret.py --instance-id INSTANCE_ID`. The
   script stores the value as an SSM `SecureString`, installs it into
   the least-privilege `target-app/openrouter-inference` Secret, and prints no
   secret material.
6. Review an initial saved Terraform plan with
   `python tools/check_phase1_plan.py PLAN`. For an application-only update, use
   `--allow-bundle-replacement`; this permits only the versioned
   `aws_s3_object.bundle` replacement. Any other destroy, replacement, public
   database, NAT, EKS, or unplanned optional feature is a stop condition.
7. Apply only the reviewed saved plan. The normal application update uses the
   existing private S3 bundle and SSM bootstrap path.
8. Confirm every deployment rollout. The application update runs mock-only
   automated integration tests and a separate live two-agent acceptance job.
   Run deployed RAG acceptance and verify that all three results report a
   non-mock provider, an actual `:free` model, positive token counts, latency,
   and exactly zero cost. Langfuse remains disabled unless free-tier
   credentials have been explicitly provided.

## Backup and restore

Run `deploy/aws/backup-postgres.sh` on the managed node with `S3_BUCKET` set.
The command creates an encrypted versioned S3 object plus a SHA-256 manifest.
Record the returned backup ID.

Restore is destructive to the current database and must be deliberate. Set
`BACKUP_ID`, set `AGENTOPS_RESTORE_CONFIRM=restore-$BACKUP_ID`, and run
`deploy/aws/restore-postgres.sh`. It verifies the checksum, quiesces writers,
restores PostgreSQL, checks the migration version, and restarts the bounded
deployments. Run the full acceptance test after restore.

## Park and resume

Before parking, ensure no experiment is active, all cleanup is verified, no job
is processing, and a fresh backup exists. Stop only the Terraform-managed
AgentOps instance. EBS, S3, alarms, SQS, Lambda, and logs remain billable; the
conservative current parked projection is approximately $8.20/month.

On resume, start only the managed AgentOps instance, wait for k3s and PostgreSQL,
check `/health/ready`, inspect the incident queue, and confirm the automatic
shutdown timer. Do not expose PostgreSQL or port 6443 publicly.

## Chaos and incident operations

Chaos manifests are canonical JSON signed with the untracked signing key.
Approval binds the exact manifest hash. One experiment may run for at most five
minutes. Baselines exclude the experiment and cooldown window. The in-cluster
controller and independent host timer both remove expired lease markers.

R0 is read-only, R1 is limited to one unhealthy controller-owned stateless pod,
R2 pauses on a PostgreSQL-checkpointed interrupt for an exact unexpired approval,
and R3 is forbidden. A missing or ambiguous evidence chain must end as
`INCONCLUSIVE`; an uncertain action outcome must escalate without replay.

## Known limitations

- The budget profile is intentionally single-node and is not highly available.
- Chaos Mesh custom resources are packaged but require an explicitly reviewed
  minimal installation before Kubernetes network experiments can run.
- Langfuse is optional and currently disabled without user-supplied free-tier
  credentials. CloudWatch remains the operational source of truth.
- Cost Explorer data can be delayed or estimated in Learner Lab, so the
  prospective ledger and later lab billing reconciliation are both required.
- The RDS and ALB profiles are conditional and have not been authorized or
  applied. The EBS PostgreSQL profile is the supported fallback.
