# Supply existing, administrator-approved roles. Never repurpose LabRole or
# expose the node role through IMDS to application pods.
variable "ebs_csi_role_arn" { type = string }
variable "broker_role_arn" { type = string }

data "aws_iam_role" "storage" {
  name = element(reverse(split("/", var.ebs_csi_role_arn)), 0)
}
data "aws_iam_role" "broker" {
  name = element(reverse(split("/", var.broker_role_arn)), 0)
}
data "aws_eks_addon_version" "pod_identity" {
  addon_name         = "eks-pod-identity-agent"
  kubernetes_version = var.kubernetes_version
  most_recent        = true
}
data "aws_eks_addon_version" "storage" {
  addon_name         = "aws-ebs-csi-driver"
  kubernetes_version = var.kubernetes_version
  most_recent        = true
}
resource "aws_eks_addon" "pod_identity" {
  cluster_name  = aws_eks_cluster.primary.name
  addon_name    = "eks-pod-identity-agent"
  addon_version = data.aws_eks_addon_version.pod_identity.version
  depends_on    = [aws_eks_node_group.primary]
}
resource "aws_eks_pod_identity_association" "storage" {
  cluster_name    = aws_eks_cluster.primary.name
  namespace       = "kube-system"
  service_account = "ebs-csi-controller-sa"
  role_arn        = var.ebs_csi_role_arn
}
resource "aws_eks_pod_identity_association" "broker" {
  cluster_name    = aws_eks_cluster.primary.name
  namespace       = "target-app"
  service_account = "agentops-broker"
  role_arn        = var.broker_role_arn
}
resource "aws_eks_addon" "storage" {
  cluster_name  = aws_eks_cluster.primary.name
  addon_name    = "aws-ebs-csi-driver"
  addon_version = data.aws_eks_addon_version.storage.version
  depends_on    = [aws_eks_addon.pod_identity, aws_eks_pod_identity_association.storage]
}
output "cluster_name" { value = aws_eks_cluster.primary.name }
output "endpoint" { value = aws_eks_cluster.primary.endpoint }
