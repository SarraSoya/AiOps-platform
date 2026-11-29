data "aws_caller_identity" "current" {}
data "aws_vpc" "default" { default = true }

data "aws_subnets" "default" {
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.default.id]
  }
  filter {
    name   = "default-for-az"
    values = ["true"]
  }
}

data "aws_ami" "al2023" {
  most_recent = true
  owners      = ["amazon"]
  filter {
    name   = "name"
    values = ["al2023-ami-2023.*-x86_64"]
  }
  filter {
    name   = "architecture"
    values = ["x86_64"]
  }
  filter {
    name   = "root-device-type"
    values = ["ebs"]
  }
}

locals {
  name        = "agentops-phase1"
  bucket_name = "agentops-phase1-${data.aws_caller_identity.current.account_id}-${var.aws_region}"
  bundle_key  = "deployment/phase1/${var.bundle_sha256}.zip"
  tags = {
    Project     = "AgentOps"
    Environment = "learner-lab"
    Phase       = "1"
    ManagedBy   = "Terraform"
    OwnerScope  = "agentops-only"
    CostCenter  = "pfe"
  }
}

resource "awscc_s3_bucket" "data" {
  bucket_name = local.bucket_name
  tags = [for key, value in local.tags : {
    key   = key
    value = value
  }]
  lifecycle { prevent_destroy = true }
}

resource "aws_s3_bucket_public_access_block" "data" {
  bucket                  = local.bucket_name
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_versioning" "data" {
  bucket = local.bucket_name
  versioning_configuration { status = "Enabled" }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "data" {
  bucket = local.bucket_name
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "data" {
  bucket = local.bucket_name
  rule {
    id     = "phase1-evidence-retention"
    status = "Enabled"
    filter { prefix = "phase1-evidence/" }
    expiration { days = 30 }
    noncurrent_version_expiration { noncurrent_days = 7 }
  }
  rule {
    id     = "deployment-bundle-retention"
    status = "Enabled"
    filter { prefix = "deployment/" }
    noncurrent_version_expiration { noncurrent_days = 7 }
  }
}

resource "aws_s3_bucket_policy" "tls_only" {
  bucket = local.bucket_name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "DenyInsecureTransport"
      Effect    = "Deny"
      Principal = "*"
      Action    = "s3:*"
      Resource  = ["arn:aws:s3:::${local.bucket_name}", "arn:aws:s3:::${local.bucket_name}/*"]
      Condition = { Bool = { "aws:SecureTransport" = "false" } }
    }]
  })
}

resource "aws_s3_object" "bundle" {
  bucket                 = local.bucket_name
  key                    = local.bundle_key
  source                 = var.bundle_path
  source_hash            = var.bundle_sha256
  server_side_encryption = "AES256"
  content_type           = "application/zip"

  depends_on = [
    awscc_s3_bucket.data,
    aws_s3_bucket_public_access_block.data,
    aws_s3_bucket_server_side_encryption_configuration.data,
    aws_s3_bucket_versioning.data,
  ]
}

resource "aws_security_group" "node" {
  name_prefix = "${local.name}-"
  description = "AgentOps Phase 1 HTTP from the operator only"
  vpc_id      = data.aws_vpc.default.id

  ingress {
    description = "Operator HTTP access"
    protocol    = "tcp"
    from_port   = 80
    to_port     = 80
    cidr_blocks = [var.operator_cidr]
  }

  egress {
    description = "HTTPS package, container, S3, and AWS API access"
    protocol    = "-1"
    from_port   = 0
    to_port     = 0
    cidr_blocks = ["0.0.0.0/0"]
  }

  lifecycle { create_before_destroy = true }
}

resource "aws_instance" "node" {
  ami                                  = data.aws_ami.al2023.id
  instance_type                        = var.instance_type
  subnet_id                            = sort(data.aws_subnets.default.ids)[0]
  associate_public_ip_address          = true
  vpc_security_group_ids               = [aws_security_group.node.id]
  iam_instance_profile                 = "LabInstanceProfile"
  instance_initiated_shutdown_behavior = "stop"

  credit_specification { cpu_credits = "standard" }
  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
    instance_metadata_tags      = "disabled"
  }
  root_block_device {
    encrypted             = true
    volume_type           = "gp3"
    volume_size           = 30
    iops                  = 3000
    throughput            = 125
    delete_on_termination = true
  }

  user_data = templatefile("${path.module}/user-data.sh.tftpl", {
    aws_region        = var.aws_region
    s3_bucket         = local.bucket_name
    bundle_key        = aws_s3_object.bundle.key
    bundle_sha256     = var.bundle_sha256
    data_volume_id    = aws_ebs_volume.postgres.id
    max_runtime_hours = var.max_runtime_hours
  })
  user_data_replace_on_change = false

  tags = { Name = local.name }
  lifecycle {
    prevent_destroy = true
    ignore_changes  = [user_data]
  }
  depends_on = [aws_s3_object.bundle]
}

resource "aws_ebs_volume" "postgres" {
  availability_zone = data.aws_ami.al2023.id != "" ? data.aws_subnet.selected.availability_zone : ""
  encrypted         = true
  type              = "gp3"
  size              = 20
  iops              = 3000
  throughput        = 125
  tags              = { Name = "${local.name}-postgres" }
  lifecycle { prevent_destroy = true }
}

data "aws_subnet" "selected" { id = sort(data.aws_subnets.default.ids)[0] }

resource "aws_volume_attachment" "postgres" {
  device_name = "/dev/sdf"
  volume_id   = aws_ebs_volume.postgres.id
  instance_id = aws_instance.node.id
}

