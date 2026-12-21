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
