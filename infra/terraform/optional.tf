resource "aws_ecr_repository" "application" {
  count                = var.enable_ecr ? 1 : 0
  name                 = "agentops-application"
  image_tag_mutability = "IMMUTABLE"
  force_delete         = false
  image_scanning_configuration { scan_on_push = true }
  encryption_configuration { encryption_type = "AES256" }
  tags = merge(local.tags, { Phase = "7" })
}

resource "aws_ecr_lifecycle_policy" "application" {
  count      = var.enable_ecr ? 1 : 0
  repository = aws_ecr_repository.application[0].name
  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "Retain the ten newest images"
      selection = {
        tagStatus   = "any"
        countType   = "imageCountMoreThan"
        countNumber = 10
      }
      action = { type = "expire" }
    }]
  })
}

resource "aws_security_group" "worker" {
  count       = var.enable_optional_worker ? 1 : 0
  name_prefix = "agentops-worker-"
  description = "Optional bounded k3s failover worker"
  vpc_id      = data.aws_vpc.default.id
  egress {
    protocol    = "-1"
    from_port   = 0
    to_port     = 0
    cidr_blocks = ["0.0.0.0/0"]
  }
  tags = merge(local.tags, { Phase = "7" })
}

resource "aws_security_group_rule" "worker_to_k3s" {
  count                    = var.enable_optional_worker ? 1 : 0
  type                     = "ingress"
  description              = "Optional worker joins the private k3s API"
  from_port                = 6443
  to_port                  = 6443
  protocol                 = "tcp"
  security_group_id        = aws_security_group.node.id
  source_security_group_id = aws_security_group.worker[0].id
}

resource "aws_instance" "worker" {
  count                                = var.enable_optional_worker ? 1 : 0
  ami                                  = data.aws_ami.al2023.id
  instance_type                        = "t3.medium"
  subnet_id                            = sort(data.aws_subnets.default.ids)[0]
  associate_public_ip_address          = false
  vpc_security_group_ids               = [aws_security_group.worker[0].id]
  iam_instance_profile                 = "LabInstanceProfile"
  instance_initiated_shutdown_behavior = "stop"
  credit_specification { cpu_credits = "standard" }
  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }
  root_block_device {
    encrypted             = true
    volume_type           = "gp3"
    volume_size           = 20
    delete_on_termination = true
  }
  user_data = <<-EOT
    #!/usr/bin/env bash
    set -Eeuo pipefail
    curl -sfL https://get.k3s.io | K3S_URL='https://${aws_instance.node.private_ip}:6443' K3S_TOKEN='${var.worker_join_token}' INSTALL_K3S_VERSION='v1.31.4+k3s1' sh -
    shutdown -h +${var.max_runtime_hours * 60}
  EOT
  tags      = merge(local.tags, { Name = "agentops-phase7-worker", Phase = "7" })
  lifecycle { prevent_destroy = true }
}

resource "aws_security_group" "database" {
  count       = var.database_profile != "ebs_pgvector" ? 1 : 0
  name_prefix = "agentops-postgres-"
  description = "Private PostgreSQL access from the AgentOps node only"
  vpc_id      = data.aws_vpc.default.id
  ingress {
    protocol  = "tcp"
    from_port = 5432
    to_port   = 5432
    security_groups = concat(
      [aws_security_group.node.id],
      var.enable_ha_profile ? [aws_security_group.ha_node[0].id] : [],
    )
  }
  egress {
    protocol    = "-1"
    from_port   = 0
    to_port     = 0
    cidr_blocks = ["0.0.0.0/0"]
  }
  tags = merge(local.tags, { Phase = "7" })
}

resource "aws_db_subnet_group" "database" {
  count      = var.database_profile != "ebs_pgvector" ? 1 : 0
  name       = "agentops-postgres"
  subnet_ids = data.aws_subnets.default.ids
  tags       = merge(local.tags, { Phase = "7" })
}

resource "aws_db_instance" "database" {
  count                        = var.database_profile != "ebs_pgvector" ? 1 : 0
  identifier                   = "agentops-postgres"
  engine                       = "postgres"
  engine_version               = "16.4"
  instance_class               = "db.t4g.small"
  allocated_storage            = 20
  max_allocated_storage        = 20
  storage_type                 = "gp2"
  storage_encrypted            = true
  db_name                      = "agentops"
  username                     = "agentops"
  password                     = var.rds_password
  publicly_accessible          = false
  multi_az                     = var.database_profile == "rds_multi_az"
  vpc_security_group_ids       = [aws_security_group.database[0].id]
  db_subnet_group_name         = aws_db_subnet_group.database[0].name
  backup_retention_period      = 1
  deletion_protection          = true
  skip_final_snapshot          = false
  final_snapshot_identifier    = "agentops-postgres-final"
  auto_minor_version_upgrade   = true
  apply_immediately            = false
  performance_insights_enabled = false
  tags                         = merge(local.tags, { Phase = "7" })
  lifecycle { prevent_destroy = true }
}

resource "aws_security_group" "alb" {
  count       = var.enable_optional_alb ? 1 : 0
  name_prefix = "agentops-alb-"
  description = "Optional TLS entry point restricted to the operator"
  vpc_id      = data.aws_vpc.default.id
  ingress {
    protocol    = "tcp"
    from_port   = 443
    to_port     = 443
    cidr_blocks = [var.operator_cidr]
  }
  egress {
    protocol        = "tcp"
    from_port       = 80
    to_port         = 80
    security_groups = [aws_security_group.node.id]
  }
  tags = merge(local.tags, { Phase = "7" })
}

resource "aws_security_group_rule" "alb_to_node" {
  count                    = var.enable_optional_alb ? 1 : 0
  type                     = "ingress"
  from_port                = 80
  to_port                  = 80
  protocol                 = "tcp"
  security_group_id        = aws_security_group.node.id
  source_security_group_id = aws_security_group.alb[0].id
}

resource "aws_lb" "application" {
  count                      = var.enable_optional_alb ? 1 : 0
  name                       = "agentops-application"
  internal                   = false
  load_balancer_type         = "application"
  security_groups            = [aws_security_group.alb[0].id]
  subnets                    = data.aws_subnets.default.ids
  enable_deletion_protection = true
  drop_invalid_header_fields = true
  tags                       = merge(local.tags, { Phase = "7" })
}

resource "aws_lb_target_group" "application" {
  count    = var.enable_optional_alb ? 1 : 0
  name     = "agentops-application"
  port     = 80
  protocol = "HTTP"
  vpc_id   = data.aws_vpc.default.id
  health_check { path = "/health/ready" }
  tags = merge(local.tags, { Phase = "7" })
}

resource "aws_lb_target_group_attachment" "application" {
  count            = var.enable_optional_alb ? 1 : 0
  target_group_arn = aws_lb_target_group.application[0].arn
  target_id        = aws_instance.node.id
  port             = 80
}

resource "aws_lb_listener" "https" {
  count             = var.enable_optional_alb ? 1 : 0
  load_balancer_arn = aws_lb.application[0].arn
  port              = 443
  protocol          = "HTTPS"
  ssl_policy        = "ELBSecurityPolicy-TLS13-1-2-2021-06"
  certificate_arn   = var.alb_certificate_arn
  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.application[0].arn
  }
}

check "optional_feature_prerequisites" {
  assert {
    condition     = !var.enable_optional_worker || length(var.worker_join_token) >= 20
    error_message = "The optional worker requires a short-lived k3s join token."
  }
  assert {
    condition     = !var.enable_optional_alb || can(regex("^arn:aws:acm:us-east-1:[0-9]{12}:certificate/", var.alb_certificate_arn))
    error_message = "The optional ALB requires an ACM certificate in us-east-1."
  }
  assert {
    condition     = var.database_profile == "ebs_pgvector" || length(var.rds_password) >= 24
    error_message = "The conditional RDS profile requires a strong untracked password."
  }
}
