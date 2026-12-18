variable "aws_region" {
  description = "Learner Lab region validated during preflight."
  type        = string
  default     = "us-east-1"

  validation {
    condition     = var.aws_region == "us-east-1"
    error_message = "Phase 1 is costed and permission-tested only in us-east-1."
  }
}

variable "operator_cidr" {
  description = "Single operator IPv4 CIDR allowed to reach HTTP port 80."
  type        = string

  validation {
    condition     = can(cidrhost(var.operator_cidr, 0)) && endswith(var.operator_cidr, "/32")
    error_message = "operator_cidr must be an explicit IPv4 /32."
  }
}

variable "bundle_path" {
  description = "Generated Phase 1 source bundle."
  type        = string
  default     = "../../artifacts/phase1-bundle.zip"
}

variable "bundle_sha256" {
  description = "SHA-256 of the generated Phase 1 source bundle."
  type        = string

  validation {
    condition     = can(regex("^[0-9a-f]{64}$", var.bundle_sha256))
    error_message = "bundle_sha256 must be a lowercase SHA-256 digest."
  }
}

variable "instance_type" {
  type    = string
  default = "t3.large"

  validation {
    condition     = var.instance_type == "t3.large"
    error_message = "The accepted Phase 1 profile is pinned to t3.large."
  }
}

variable "max_runtime_hours" {
  type    = number
  default = 8

  validation {
    condition     = var.max_runtime_hours >= 1 && var.max_runtime_hours <= 8
    error_message = "The Phase 1 automatic shutdown deadline cannot exceed eight hours."
  }
}

variable "enable_ecr" {
  description = "Create the small immutable image repository only when image push is required."
  type        = bool
  default     = false
}

variable "enable_optional_worker" {
  description = "Enable a private t3.medium worker for a manually approved failover experiment."
  type        = bool
  default     = false
}

variable "worker_join_token" {
  description = "Untracked short-lived k3s join token used only when the optional worker is enabled."
  type        = string
  sensitive   = true
  default     = ""
}

variable "database_profile" {
  description = "Select the accepted EBS PostgreSQL fallback, single-AZ RDS, or optional Multi-AZ RDS profile."
  type        = string
  default     = "ebs_pgvector"
  validation {
    condition     = contains(["ebs_pgvector", "rds_gp2", "rds_multi_az"], var.database_profile)
    error_message = "database_profile must be ebs_pgvector, rds_gp2, or rds_multi_az."
  }
}

variable "rds_password" {
  description = "Untracked database password required only by rds_gp2."
  type        = string
  sensitive   = true
  default     = ""
}

variable "enable_optional_alb" {
  description = "Enable the operator-restricted TLS ALB only when certificate prerequisites exist."
  type        = bool
  default     = false
}

variable "alb_certificate_arn" {
  description = "Existing ACM certificate for the optional TLS listener."
  type        = string
  default     = ""
}

variable "enable_ha_profile" {
  description = "Prepare three k3s servers across AZs and a TLS ALB. Disabled because it creates billable resources."
  type        = bool
  default     = false
}

variable "ha_instance_type" {
  description = "Economical k3s server size for the optional three-node profile."
  type        = string
  default     = "t3.medium"
  validation {
    condition     = contains(["t3.medium", "t3.large"], var.ha_instance_type)
    error_message = "ha_instance_type must be t3.medium or t3.large."
  }
}

variable "ha_join_token" {
  description = "Untracked k3s server token required only by the optional HA profile."
  type        = string
  sensitive   = true
  default     = ""
}

variable "ha_certificate_arn" {
  description = "Existing us-east-1 ACM certificate required by the optional HA ALB."
  type        = string
  default     = ""
}

