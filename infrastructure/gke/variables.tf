variable "project_id" {
  description = "Google Cloud project ID where all resources will be created."
  type        = string
  nullable    = false

  validation {
    condition     = length(trimspace(var.project_id)) > 0 && trimspace(var.project_id) == var.project_id
    error_message = "Provide a non-empty project ID without surrounding whitespace."
  }
}

variable "region" {
  description = "Google Cloud region for the regional GKE Standard cluster and subnet."
  type        = string
  nullable    = false

  validation {
    condition     = can(regex("^[a-z]+-[a-z]+[0-9]+$", var.region))
    error_message = "Specify a region such as europe-west2, without a zone suffix."
  }
}

variable "cluster_name" {
  description = "Cluster name and prefix for network resources and the node service account."
  type        = string
  nullable    = false

  validation {
    condition     = can(regex("^[a-z]([a-z0-9-]{0,23}[a-z0-9])?$", var.cluster_name))
    error_message = "Use 1 to 25 lowercase letters, digits or hyphens, starting with a letter and ending with a letter or digit. The node account adds the suffix -node."
  }
}

variable "kubernetes_version" {
  description = "Reviewed Regular channel minimum. Only unlock may preserve an unset minimum."
  type        = string
  default     = "1.37.3-gke.1094000"
  nullable    = false

  validation {
    condition     = var.kubernetes_version == "" || can(regex("^[0-9]+[.][0-9]+[.][0-9]+-gke[.][0-9]+$", var.kubernetes_version))
    error_message = "Use an exact GKE release, including the build number."
  }
}

variable "upgrade_workers" {
  description = "Set the pool version only when the existing workers are below the reviewed minimum."
  type        = bool
  default     = false
  nullable    = false
}

variable "machine_type" {
  description = "Compute Engine machine type for the primary node pool."
  type        = string
  default     = "e2-standard-2"
  nullable    = false

  validation {
    condition     = length(trimspace(var.machine_type)) > 0 && trimspace(var.machine_type) == var.machine_type
    error_message = "Provide a non-empty machine type without surrounding whitespace."
  }
}

variable "nodes_per_zone" {
  description = "Number of worker nodes in each zone of the regional node pool."
  type        = number
  default     = 1
  nullable    = false

  validation {
    condition     = var.nodes_per_zone >= 1 && floor(var.nodes_per_zone) == var.nodes_per_zone
    error_message = "The worker count per zone must be a positive integer."
  }
}

variable "deletion_protection" {
  description = "Prevent Terraform from deleting the cluster. Apply false before destroying it."
  type        = bool
  default     = true
  nullable    = false
}

variable "enable_secret_manager" {
  description = "Enable the managed CSI driver. Unlock preserves the existing setting."
  type        = bool
  default     = true
  nullable    = false
}

variable "preserve_live_cluster_config" {
  description = "During a deletion-protection-only unlock, keep the live dataplane, OpenTelemetry, cost allocation, security posture and Shielded node settings."
  type        = bool
  default     = false
  nullable    = false
}

variable "node_service_account" {
  type        = string
  nullable    = false
  description = "Worker service account created by infrastructure/bootstrap."

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]+@[a-z0-9-]+[.]iam[.]gserviceaccount[.]com$", var.node_service_account))
    error_message = "Use the full email address of the bootstrapped node service account."
  }
}
