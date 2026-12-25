# Staging operations

Keep the plan and state on the restricted administration host. Confirm the account, region, two selected subnets, role ARNs and 8-hour test deadline before approval. Review the complete saved plan using terraform show. Replan on any drift. The chart requires precreated namespaces and secrets. Run bootstrap.sh once with a dedicated deployment identity after provisioning. If interrupted, reconcile matching secret pairs before continuing.

## Access

Start an SSM session to the verified administration instance. In that session use a temporary kubeconfig with aws eks update-kubeconfig --region us-east-1 --name agentops-staging. Bind kubectl port-forward to 127.0.0.1 only. For example, run kubectl -n observability port-forward --address 127.0.0.1 svc/grafana 13000:3000. On the client use:

    aws ssm start-session --region us-east-1 --target INSTANCE_ID --document-name AWS-StartPortForwardingSession --parameters '{"portNumber":["13000"],"localPortNumber":["13000"]}'

Use distinct host and client ports for observability/prometheus (9090), agentops/agentops-api (8080), target-app/postgres (5432), and the Langfuse web service once installed. Require separate approval for pods/portforward creation. The observer group has read access only. Close both sessions after use.

## Teardown

At test hour eight disable the deployment environment and stop fault injection, investigation workers and remediation. Export incident evidence to the approved destination. Record the staging volume IDs before removing releases. Uninstall application releases, then observability. PostgreSQL StatefulSet deletion retains its PVC. Obtain data deletion approval before deleting the staging claim and wait for CSI to remove the corresponding EBS volume. Keep CSI and workers running until this finishes.

Inventory staging bucket object versions, delete markers and ECR image digests. Obtain approval for removal of these exact staging objects before emptying the versioned bucket and immutable repository. Preserve shared resources. From the original state directory run terraform plan -destroy -out=destroy.plan and terraform show destroy.plan. Verify ownership against the approved inventory and obtain destruction approval before terraform apply destroy.plan. Check EKS, EC2, EBS, public addresses, CloudWatch log groups, SQS, ECR, IAM and S3 for staging leftovers. Record billed time and check Cost Explorer again after billing updates. The existing administration host continues billing.
