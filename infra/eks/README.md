# Primary EKS infrastructure

This is the primary deployment target. `infra/staging` is superseded; do not apply its saved eight-resource plan. The old `infra/terraform` state continues to own the rollback k3s infrastructure. Never move or import that state into this root.

The primary profile uses the existing lab VPC and EKS cluster/node roles, private API, two zonal managed node groups (one t3.xlarge per zone), deletion protection and Terraform prevent_destroy. There is no timed teardown. The larger nodes leave room for PostgreSQL replicas, the broker and telemetry during node replacement. Actual failover capacity remains an acceptance test.

Two existing, scoped roles are required: `TF_VAR_ebs_csi_role_arn` and `TF_VAR_broker_role_arn`. Their trust must permit `pods.eks.amazonaws.com` with sts:AssumeRole and sts:TagSession. Storage needs the EBS CSI policy; broker needs only the existing S3 document prefixes, SQS receive/delete/attributes, the bounded CloudWatch operations and any approved read-only infrastructure status calls. A lab administrator must supply these if role creation/trust updates are unavailable. The observed LabRole and LabEks roles do not have this trust. Do not change their shared trust or inject administrator credentials into pods.

Run `bash infra/eks/lab-plan.sh` from the authorized voclabs CloudShell. It writes `primary.plan` and private review artifacts. Review the plan before applying that exact file. AWS API success, not IAM simulation alone, establishes whether the lab permits each operation. Application secrets never enter Terraform. The EBS add-on and broker service account use Pod Identity.

Use a private VPC-connected installer. Public CloudShell cannot reach the Kubernetes API. VPC CloudShell has no public internet route merely because its subnet is public; package images/manifests before entering it or use an approved private networking path. Keep temporary lab credentials out of the existing EC2 host. Any lightweight replacement administration instance requires an explicit design and permission review; none is provisioned here.

The full migration, acceptance and rollback procedure is in [the migration runbook](../../docs/operations/eks-primary-migration.md).
