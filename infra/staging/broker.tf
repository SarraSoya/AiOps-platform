resource "aws_s3_bucket" "documents" {
  bucket_prefix = "agentops-stage-docs-"
}
resource "aws_s3_bucket_versioning" "documents" {
  bucket = aws_s3_bucket.documents.id
  versioning_configuration {
    status = "Enabled"
  }
}
resource "aws_sqs_queue" "events" {
  name                    = "agentops-staging-events"
  sqs_managed_sse_enabled = true
}
resource "aws_iam_role" "broker" {
  name = "agentops-staging-broker"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow"
      Principal = { Service = "pods.eks.amazonaws.com" }
      Action = ["sts:AssumeRole", "sts:TagSession"]
      Condition = {
        StringEquals = {
          "aws:SourceAccount" = var.account_id
          "aws:RequestTag/kubernetes-namespace" = "target-app"
          "aws:RequestTag/kubernetes-service-account" = "s3-broker"
          "aws:RequestTag/eks-cluster-name" = aws_eks_cluster.staging.name
        }
      }
    }]
  })
}
resource "aws_iam_role_policy" "broker" {
  role = aws_iam_role.broker.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["s3:ListBucket"], Resource = aws_s3_bucket.documents.arn },
      { Effect = "Allow", Action = ["s3:PutObject", "s3:GetObjectVersion"], Resource = "${aws_s3_bucket.documents.arn}/documents/*" },
      { Effect = "Allow", Action = ["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes"], Resource = aws_sqs_queue.events.arn }
    ]
  })
}
resource "aws_eks_pod_identity_association" "broker" {
  cluster_name    = aws_eks_cluster.staging.name
  namespace       = "target-app"
  service_account = "s3-broker"
  role_arn        = aws_iam_role.broker.arn
  depends_on      = [aws_eks_addon.identity]
}
output "bucket" { value = aws_s3_bucket.documents.id }
output "queue" { value = aws_sqs_queue.events.url }
output "repository" { value = aws_ecr_repository.backend.repository_url }

resource "aws_ssm_document" "release" {
  name          = "AgentOpsStagingRelease"
  document_type = "Command"
  content = jsonencode({
    schemaVersion = "2.2"
    description   = "Upgrade only the preinstalled staging release by immutable digest"
    parameters = {
      Digest = { type = "String", allowedPattern = "^sha256:[0-9a-f]{64}$", interpolationType = "ENV_VAR" }
    }
    mainSteps = [{
      name   = "upgrade"
      action = "aws:runShellScript"
      inputs = {
        timeoutSeconds = "600"
        runCommand = [
          "set -eu",
          "export KUBECONFIG=/etc/agentops/staging.kubeconfig",
          "test -r /etc/agentops/staging.kubeconfig",
          "test \"$(kubectl config view --minify -o jsonpath='{.clusters[0].cluster.server}')\" = '${aws_eks_cluster.staging.endpoint}'",
          "exec /usr/local/bin/helm upgrade staging /opt/agentops/chart -n agentops --reuse-values --set-string image=${aws_ecr_repository.backend.repository_url}@\"$SSM_Digest\" --atomic --timeout 8m"
        ]
      }
    }]
  })
}
