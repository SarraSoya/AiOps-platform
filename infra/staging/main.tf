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
variable "private_subnets" { type = set(string) }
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
  name     = "agentops-staging"
  role_arn = var.cluster_role_arn
  version  = var.kubernetes_version
  access_config {
    authentication_mode = "API"
  }
  vpc_config {
    subnet_ids              = var.private_subnets
    endpoint_private_access = true
    endpoint_public_access  = false
  }
  enabled_cluster_log_types = ["api", "audit", "authenticator"]
}

resource "aws_eks_node_group" "staging" {
  cluster_name    = aws_eks_cluster.staging.name
  node_group_name = "staging"
  node_role_arn   = var.node_role_arn
  subnet_ids      = var.private_subnets
  instance_types  = ["m6i.large"]
  scaling_config {
    desired_size = 2
    min_size     = 2
    max_size     = 3
  }
}
