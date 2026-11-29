# Terraform deployment

ADR-026 authorizes progressive AWS-first provisioning. Phase 1 creates only the
single k3s node, encrypted EBS storage, private versioned S3 storage, and a
project security group. Plans, state, generated bundles, and credentials remain
untracked. Existing lab resources are data sources only.
