terraform {
  required_version = ">= 1.6"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }
}

variable "region" {
  type    = string
  default = "us-east-1"
  validation {
    condition     = var.region == "us-east-1"
    error_message = "Learner Lab primary EKS is restricted to us-east-1."
  }
}
variable "account_id" { type = string }
data "aws_caller_identity" "current" {}
check "passrole_identity" {
  assert {
    condition     = startswith(data.aws_caller_identity.current.arn, "arn:aws:sts::${var.account_id}:assumed-role/voclabs/")
    error_message = "Inventory only. EC2 lacks PassRole. Re-plan in the Learner Lab CloudShell as voclabs before approval."
  }
}
variable "worker_subnets" {
  type = set(string)
  validation {
    condition     = length(var.worker_subnets) == 2
    error_message = "Exactly two subnets required."
  }
}
variable "admin_sg" { type = string }
variable "admin_role" { type = string }
variable "kubernetes_version" { type = string }
variable "cluster_role_arn" { type = string }
variable "node_role_arn" { type = string }

provider "aws" {
  region              = var.region
  allowed_account_ids = [var.account_id]
  default_tags {
    tags = { Environment = "primary", Project = "agentops" }
  }
}

variable "enable_ecr" {
  type    = bool
  default = false
}

data "aws_subnet" "worker" {
  for_each = var.worker_subnets
  id       = each.key
}

data "aws_security_group" "admin" {
  id = var.admin_sg
}

resource "aws_ecr_repository" "backend" {
  count                = var.enable_ecr ? 1 : 0
  name                 = "agentops-primary/backend"
  image_tag_mutability = "IMMUTABLE"
  image_scanning_configuration {
    scan_on_push = true
  }
}

resource "aws_cloudwatch_log_group" "control" {
  name              = "/aws/eks/agentops-primary/cluster"
  retention_in_days = 14
}

resource "aws_eks_cluster" "primary" {
  deletion_protection = true
  lifecycle {
    prevent_destroy = true
    precondition {
      condition = alltrue([
        strcontains(data.aws_iam_role.storage.assume_role_policy, "pods.eks.amazonaws.com"),
        strcontains(data.aws_iam_role.storage.assume_role_policy, "sts:TagSession"),
        strcontains(data.aws_iam_role.broker.assume_role_policy, "pods.eks.amazonaws.com"),
        strcontains(data.aws_iam_role.broker.assume_role_policy, "sts:TagSession")
      ])
      error_message = "Existing storage and broker roles must support EKS Pod Identity. Do not inject temporary lab credentials into pods."
    }
    precondition {
      condition     = startswith(data.aws_caller_identity.current.arn, "arn:aws:sts::${var.account_id}:assumed-role/voclabs/")
      error_message = "EKS creation requires the authorized voclabs CloudShell session; LabRole is inventory-only."
    }
    precondition {
      condition = length(distinct([for s in data.aws_subnet.worker : s.availability_zone])) == 2 && alltrue([
        for s in data.aws_subnet.worker : s.vpc_id == data.aws_security_group.admin.vpc_id && s.map_public_ip_on_launch && s.available_ip_address_count >= 16
      ])
      error_message = "Two zones in the administration VPC with public IP assignment and spare addresses are required."
    }
  }
  depends_on = [aws_cloudwatch_log_group.control]
  name       = "agentops-primary"
  role_arn   = var.cluster_role_arn
  version    = var.kubernetes_version
  access_config {
    authentication_mode                         = "API"
    bootstrap_cluster_creator_admin_permissions = false
  }
  vpc_config {
    subnet_ids              = var.worker_subnets
    endpoint_private_access = true
    endpoint_public_access  = false
  }
  enabled_cluster_log_types = ["api", "audit", "authenticator"]
}

resource "aws_vpc_security_group_ingress_rule" "admin" {
  security_group_id            = aws_eks_cluster.primary.vpc_config[0].cluster_security_group_id
  referenced_security_group_id = var.admin_sg
  ip_protocol                  = "tcp"
  from_port                    = 443
  to_port                      = 443
}

resource "aws_eks_access_entry" "admin" {
  cluster_name      = aws_eks_cluster.primary.name
  principal_arn     = var.admin_role
  kubernetes_groups = ["agentops-primary-operators"]
}

resource "aws_eks_access_entry" "installer" {
  cluster_name  = aws_eks_cluster.primary.name
  principal_arn = "arn:aws:iam::${var.account_id}:role/voclabs"
}

resource "aws_eks_access_policy_association" "bootstrap" {
  cluster_name  = aws_eks_cluster.primary.name
  principal_arn = aws_eks_access_entry.installer.principal_arn
  policy_arn    = "arn:aws:eks::aws:cluster-access-policy/AmazonEKSClusterAdminPolicy"
  access_scope {
    type = "cluster"
  }
}

resource "aws_eks_node_group" "primary" {
  lifecycle { prevent_destroy = true }
  for_each        = var.worker_subnets
  cluster_name    = aws_eks_cluster.primary.name
  node_group_name = "primary-${each.key}"
  node_role_arn   = var.node_role_arn
  subnet_ids      = [each.key]
  instance_types  = ["t3.xlarge"]
  launch_template {
    id      = aws_launch_template.worker.id
    version = tostring(aws_launch_template.worker.latest_version)
  }
  scaling_config {
    desired_size = 1
    min_size     = 1
    max_size     = 1
  }
}
