resource "aws_iam_role" "ebs" {
  name = "agentops-staging-ebs"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow"
      Principal = { Service = "pods.eks.amazonaws.com" }
      Action = ["sts:AssumeRole", "sts:TagSession"]
      Condition = {
        StringEquals = {
          "aws:SourceAccount"                 = var.account_id
          "aws:RequestTag/kubernetes-namespace" = "kube-system"
          "aws:RequestTag/kubernetes-service-account" = "ebs-csi-controller-sa"
          "aws:RequestTag/eks-cluster-name" = aws_eks_cluster.staging.name
        }
      }
    }]
  })
}

resource "aws_iam_role_policy_attachment" "ebs" {
  role       = aws_iam_role.ebs.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonEBSCSIDriverPolicy"
}

resource "aws_eks_addon" "identity" {
  cluster_name = aws_eks_cluster.staging.name
  addon_name   = "eks-pod-identity-agent"
  depends_on   = [aws_eks_node_group.staging]
}

resource "aws_eks_addon" "ebs" {
  cluster_name = aws_eks_cluster.staging.name
  addon_name   = "aws-ebs-csi-driver"
  pod_identity_association {
    role_arn        = aws_iam_role.ebs.arn
    service_account = "ebs-csi-controller-sa"
  }
  depends_on = [aws_eks_addon.identity, aws_iam_role_policy_attachment.ebs]
}

resource "aws_cloudwatch_log_group" "control" {
  name              = "/aws/eks/agentops-staging/cluster"
  retention_in_days = 1
}
