variable "project_id" {
  type        = string
  nullable    = false
  description = "Dedicated billing-enabled GCP project for allistera/sre."

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]$", var.project_id))
    error_message = "Provide a valid Google Cloud project ID."
  }
}

variable "region" {
  type        = string
  nullable    = false
  description = "GKE and state bucket location."
  default     = "europe-west2"

  validation {
    condition     = can(regex("^[a-z]+-[a-z]+[0-9]+$", var.region))
    error_message = "Specify a region, without a zone suffix."
  }
}

variable "cluster_name" {
  type        = string
  nullable    = false
  description = "GKE cluster name and node identity prefix."
  default     = "sre-cluster"

  validation {
    condition     = can(regex("^[a-z]([a-z0-9-]{0,23}[a-z0-9])?$", var.cluster_name))
    error_message = "Provide a valid GKE cluster name of at most 25 characters."
  }
}

variable "billing_account" {
  type        = string
  nullable    = false
  description = "Billing account ID linked to the project, for the spend budget."

  validation {
    condition     = can(regex("^[0-9A-F]{6}-[0-9A-F]{6}-[0-9A-F]{6}$", var.billing_account))
    error_message = "Use the billing account ID, such as 012345-6789AB-CDEF01."
  }
}

variable "monthly_budget_gbp" {
  type        = number
  nullable    = false
  description = "Monthly project budget in pounds. The billing account must bill in GBP."
  default     = 100

  validation {
    condition     = var.monthly_budget_gbp >= 1 && floor(var.monthly_budget_gbp) == var.monthly_budget_gbp
    error_message = "Use a whole number of pounds of at least 1."
  }
}

variable "github_repository" {
  type        = string
  nullable    = false
  description = "GitHub repository allowed to federate with Google Cloud."
  default     = "allistera/sre"

  validation {
    condition     = can(regex("^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", var.github_repository))
    error_message = "Use the owner/repository format."
  }
}

variable "github_owner_id" {
  type        = string
  nullable    = false
  description = "Numeric GitHub owner and authorized dispatcher actor ID."
  default     = "80728"

  validation {
    condition     = can(regex("^[0-9]+$", var.github_owner_id))
    error_message = "Provide a numeric GitHub owner ID."
  }
}

variable "github_repository_id" {
  type        = string
  nullable    = false
  description = "Numeric GitHub repository ID pinned in the OIDC trust condition."
  default     = "1503518526"

  validation {
    condition     = can(regex("^[0-9]+$", var.github_repository_id))
    error_message = "Provide a numeric GitHub repository ID."
  }
}
