# Optional high-availability profile. Every resource is disabled by default and
# must be reviewed in a saved Terraform plan before enable_ha_profile is set.

locals {
  ha_subnet_ids = slice(sort(data.aws_subnets.default.ids), 0, min(3, length(data.aws_subnets.default.ids)))
}

resource "aws_security_group" "ha_node" {
  count       = var.enable_ha_profile ? 1 : 0
  name_prefix = "agentops-ha-node-"
  description = "Three-node k3s server traffic for the optional HA profile"
  vpc_id      = data.aws_vpc.default.id

  ingress {
    description = "k3s server and etcd peer traffic"
    protocol    = "tcp"
    from_port   = 2379
    to_port     = 6443
    self        = true
  }
  ingress {
    description = "Flannel VXLAN between k3s servers"
    protocol    = "udp"
    from_port   = 8472
    to_port     = 8472
    self        = true
  }
  ingress {
    description = "Kubelet metrics and probes between k3s servers"
    protocol    = "tcp"
    from_port   = 10250
    to_port     = 10250
    self        = true
  }
  egress {
    protocol    = "-1"
    from_port   = 0
    to_port     = 0
    cidr_blocks = ["0.0.0.0/0"]
  }
  tags = merge(local.tags, { Phase = "HA", Profile = "optional" })
}

resource "aws_security_group" "ha_alb" {
  count       = var.enable_ha_profile ? 1 : 0
  name_prefix = "agentops-ha-alb-"
  description = "Operator-restricted TLS entry point for the optional HA profile"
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
    security_groups = [aws_security_group.ha_node[0].id]
  }
  tags = merge(local.tags, { Phase = "HA", Profile = "optional" })
}

resource "aws_security_group_rule" "ha_alb_to_nodes" {
  count                    = var.enable_ha_profile ? 1 : 0
  type                     = "ingress"
  protocol                 = "tcp"
  from_port                = 80
  to_port                  = 80
  security_group_id        = aws_security_group.ha_node[0].id
  source_security_group_id = aws_security_group.ha_alb[0].id
  description              = "TLS ALB to k3s ingress"
}

resource "aws_lb" "ha" {
  count                      = var.enable_ha_profile ? 1 : 0
  name                       = "agentops-ha"
  internal                   = false
  load_balancer_type         = "application"
  security_groups            = [aws_security_group.ha_alb[0].id]
  subnets                    = local.ha_subnet_ids
  enable_deletion_protection = true
  drop_invalid_header_fields = true
  tags                       = merge(local.tags, { Phase = "HA", Profile = "optional" })
}

resource "aws_lb_target_group" "ha" {
  count    = var.enable_ha_profile ? 1 : 0
  name     = "agentops-ha"
  port     = 80
  protocol = "HTTP"
  vpc_id   = data.aws_vpc.default.id
  health_check {
    path                = "/health/ready"
    healthy_threshold   = 2
    unhealthy_threshold = 3
  }
  tags = merge(local.tags, { Phase = "HA", Profile = "optional" })
}

resource "aws_lb_listener" "ha_https" {
  count             = var.enable_ha_profile ? 1 : 0
  load_balancer_arn = aws_lb.ha[0].arn
  port              = 443
  protocol          = "HTTPS"
  ssl_policy        = "ELBSecurityPolicy-TLS13-1-2-2021-06"
  certificate_arn   = var.ha_certificate_arn
  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.ha[0].arn
  }
}

resource "aws_instance" "ha_seed" {
  count                       = var.enable_ha_profile ? 1 : 0
  ami                         = data.aws_ami.al2023.id
  instance_type               = var.ha_instance_type
  subnet_id                   = local.ha_subnet_ids[0]
  associate_public_ip_address = true
  vpc_security_group_ids      = [aws_security_group.ha_node[0].id]
  iam_instance_profile        = "LabInstanceProfile"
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
    curl -sfL https://get.k3s.io | K3S_TOKEN='${var.ha_join_token}' INSTALL_K3S_VERSION='v1.31.4+k3s1' INSTALL_K3S_EXEC='server --cluster-init --tls-san ${aws_lb.ha[0].dns_name}' sh -
    shutdown -h +${var.max_runtime_hours * 60}
  EOT
  tags      = merge(local.tags, { Name = "agentops-ha-server-1", Phase = "HA", Profile = "optional" })
}

resource "aws_instance" "ha_member" {
  count                       = var.enable_ha_profile ? 2 : 0
  ami                         = data.aws_ami.al2023.id
  instance_type               = var.ha_instance_type
  subnet_id                   = local.ha_subnet_ids[count.index + 1]
  associate_public_ip_address = true
  vpc_security_group_ids      = [aws_security_group.ha_node[0].id]
  iam_instance_profile        = "LabInstanceProfile"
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
  user_data  = <<-EOT
    #!/usr/bin/env bash
    set -Eeuo pipefail
    curl -sfL https://get.k3s.io | K3S_URL='https://${aws_instance.ha_seed[0].private_ip}:6443' K3S_TOKEN='${var.ha_join_token}' INSTALL_K3S_VERSION='v1.31.4+k3s1' INSTALL_K3S_EXEC='server --tls-san ${aws_lb.ha[0].dns_name}' sh -
    shutdown -h +${var.max_runtime_hours * 60}
  EOT
  tags       = merge(local.tags, { Name = "agentops-ha-server-${count.index + 2}", Phase = "HA", Profile = "optional" })
  depends_on = [aws_instance.ha_seed]
}

resource "aws_lb_target_group_attachment" "ha_seed" {
  count            = var.enable_ha_profile ? 1 : 0
  target_group_arn = aws_lb_target_group.ha[0].arn
  target_id        = aws_instance.ha_seed[0].id
  port             = 80
}

resource "aws_lb_target_group_attachment" "ha_member" {
  count            = var.enable_ha_profile ? 2 : 0
  target_group_arn = aws_lb_target_group.ha[0].arn
  target_id        = aws_instance.ha_member[count.index].id
  port             = 80
}

check "ha_profile_prerequisites" {
  assert {
    condition     = !var.enable_ha_profile || length(data.aws_subnets.default.ids) >= 3
    error_message = "The HA profile requires three default subnets in distinct Availability Zones."
  }
  assert {
    condition     = !var.enable_ha_profile || length(var.ha_join_token) >= 32
    error_message = "The HA profile requires an untracked k3s join token of at least 32 characters."
  }
  assert {
    condition     = !var.enable_ha_profile || can(regex("^arn:aws:acm:us-east-1:[0-9]{12}:certificate/", var.ha_certificate_arn))
    error_message = "The HA profile requires an existing ACM certificate in us-east-1."
  }
  assert {
    condition     = !var.enable_ha_profile || var.database_profile == "rds_multi_az"
    error_message = "The HA compute profile requires database_profile=rds_multi_az."
  }
}
