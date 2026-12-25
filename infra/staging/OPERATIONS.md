# Learner Lab, us-east-1

SUPERSEDED by [primary EKS](../eks/README.md). Do not apply the saved staging
plan. The eight-hour teardown procedure below is historical and does not apply
to primary EKS. Keep this root separate from both primary and k3s Terraform state.

Use the existing lab session in AWS CloudShell to run bash lab-plan.sh from infra/staging. The plan is for review only. LabRole on EC2 can inventory the environment, but its PassRole simulation failed. Never transfer the lab session to that instance. Review the caller, eight additions, cost and expiry before requesting approval. Preserve state in a private durable location for teardown.

The shared instance profile has observer access only. The installer is the existing voclabs role. Its EKS access association grants cluster administration inside the disposable staging cluster. Use the installer for initial installation over a private connection. A local shell on the EC2 host using LabRole cannot install cluster-scoped resources. The Kubernetes API accepts traffic from the existing administration security group on 443. Verify group membership before applying.

## Hosted release

The staging review workflow assembles manifests from deploy/observability and the Gate 2 manifests. Repeat the same copy step on the approved cloud deployment host before packaging Helm. Use bootstrap.sh only on the verified staging context for initial observability credentials. Keep Grafana and Prometheus internal. Run kubectl -n observability port-forward --address 127.0.0.1 svc/grafana 13000:3000 under an identity with port-forward permission. Tunnel that loopback port with the SSM AWS-StartPortForwardingSession document. Use port 9090 for Prometheus. Close both sessions when done.

The manual staging-release workflow publishes an immutable digest to GHCR with the GitHub job token. Keep the package private and use a read-only package credential for pulls on the cloud host. Never put credentials in SSM command text. Gate application upgrades on a verified digest, matching kubeconfig endpoint, working private database and broker, and a successful server-side dry run. Existing k3s uses target-app ClusterIP services. Do not open PostgreSQL, broker, or k3s ports to the internet. Do not overwrite the existing k3s deployment. Use an isolated namespace and database for any future application test.

## Shutdown

Reserve one hour for teardown after eight hours of testing. Disable injections and remediation, export evidence, remove only the staging Helm release, and inventory any residual load balancers, volumes and interfaces. Use the original state and lab session for terraform plan -destroy -out=destroy.plan. Inspect terraform show destroy.plan and obtain approval for deletion. Verify that the existing EC2 instance, VPC, security group, k3s data and lab IAM roles are excluded. After approved teardown verify the cluster, managed nodes, staging ingress rule and log group have gone. Check for unplanned ECR artifacts if the optional repository was enabled. Existing administration instance charges continue.
