# Terraform deployment

ADR-026 authorizes progressive AWS-first provisioning. Phase 1 creates only the
single k3s node, encrypted EBS storage, private versioned S3 storage, and a
project security group. Plans, state, generated bundles, and credentials remain
untracked. Existing lab resources are data sources only.

Phase 7 adds disabled-by-default gates for ECR, a private failover worker,
private Single-AZ RDS, and an operator-restricted TLS ALB. The accepted
`ebs_pgvector` profile remains the default. Never enable an optional feature
without a refreshed inventory, cost projection, reviewed plan, and the stated
token/certificate/password prerequisite.
