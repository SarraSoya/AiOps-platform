terraform {
  required_version = ">= 1.6"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }
}

variable "region" { type = string }
variable "account_id" { type = string }
variable "worker_subnets" { type = set(string) }
variable "admin_sg" { type = string }
variable "admin_role" { type = string }
variable "kubernetes_version" { type = string }
variable "cluster_role_arn" { type = string }
variable "node_role_arn" { type = string }

provider "aws" {
  region              = var.region
  allowed_account_ids = [var.account_id]
  default_tags {
    tags = { Environment = "staging", Project = "agentops" }
  }
}

resource "aws_ecr_repository" "backend" {
  name                 = "agentops-staging/backend"
  image_tag_mutability = "IMMUTABLE"
  image_scanning_configuration {
    scan_on_push = true
  }
}

resource "aws_eks_cluster" "staging" {
  depends_on = [aws_cloudwatch_log_group.control]
  name     = "agentops-staging"
  role_arn = var.cluster_role_arn
  version  = var.kubernetes_version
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
  security_group_id            = aws_eks_cluster.staging.vpc_config[0].cluster_security_group_id
  referenced_security_group_id = var.admin_sg
  ip_protocol                  = "tcp"
  from_port                    = 443
  to_port                      = 443
}

resource "aws_eks_access_entry" "admin" {
  cluster_name      = aws_eks_cluster.staging.name
  principal_arn     = var.admin_role
  kubernetes_groups = ["agentops-staging-operators"]
}

resource "aws_eks_node_group" "staging" {
  for_each        = var.worker_subnets
  cluster_name    = aws_eks_cluster.staging.name
  node_group_name = "staging-${each.key}"
  node_role_arn   = var.node_role_arn
  subnet_ids      = [each.key]
  instance_types  = ["t3.large"]
  disk_size       = 20
  scaling_config {
    desired_size = 1
    min_size     = 1
    max_size     = 1
  }
}
