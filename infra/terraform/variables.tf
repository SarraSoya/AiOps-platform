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

