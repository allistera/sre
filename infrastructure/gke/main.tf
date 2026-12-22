resource "google_container_cluster" "this" {
  project             = var.project_id
  name                = var.cluster_name
  location            = var.region
  enable_autopilot    = false
  initial_node_count  = 0
  deletion_protection = var.deletion_protection
  min_master_version  = var.kubernetes_version != "" ? var.kubernetes_version : null

  release_channel {
    channel = "REGULAR"
  }

  network         = google_compute_network.this.self_link
  subnetwork      = google_compute_subnetwork.this.self_link
  networking_mode = "VPC_NATIVE"

  # Leave this computed field unset during unlock to preserve legacy clusters.
  datapath_provider = var.preserve_dataplane_on_unlock ? null : "ADVANCED_DATAPATH"

  secret_manager_config {
    enabled = var.enable_secret_manager
  }

  # Like the dataplane, the provider retains this computed block if omitted.
  dynamic "managed_opentelemetry_config" {
    for_each = var.preserve_dataplane_on_unlock ? [] : [true]
    content {
      scope = "COLLECTION_AND_INSTRUMENTATION_COMPONENTS"
    }
  }

  gateway_api_config {
    channel = "CHANNEL_STANDARD"
  }

  # Unlock omits these computed blocks to keep the live settings.
  dynamic "cost_management_config" {
    for_each = var.preserve_dataplane_on_unlock ? [] : [true]
    content {
      enabled = true
    }
  }

  # Configuration auditing only. GKE removed workload vulnerability scanning.
  dynamic "security_posture_config" {
    for_each = var.preserve_dataplane_on_unlock ? [] : [true]
    content {
      mode               = "BASIC"
      vulnerability_mode = "VULNERABILITY_DISABLED"
    }
  }

  logging_config {
    enable_components = ["SYSTEM_COMPONENTS", "WORKLOADS"]
  }

  monitoring_config {
    enable_components = [
      "SYSTEM_COMPONENTS", "STORAGE", "HPA", "POD", "DAEMONSET", "DEPLOYMENT",
      "STATEFULSET", "CADVISOR", "KUBELET", "DCGM", "JOBSET",
    ]

    managed_prometheus {
      enabled = true
    }

    # Omit this computed block on unlock to preserve the live relay setting.
    dynamic "advanced_datapath_observability_config" {
      for_each = var.preserve_dataplane_on_unlock ? [] : [true]
      content {
        enable_relay   = true
        enable_metrics = false
      }
    }
  }

  ip_allocation_policy {
    cluster_secondary_range_name  = "pods"
    services_secondary_range_name = "services"
  }

  private_cluster_config {
    enable_private_nodes   = true
    master_ipv4_cidr_block = "172.16.0.0/28"
  }

  control_plane_endpoints_config {
    dns_endpoint_config {
      allow_external_traffic = true
    }

    ip_endpoints_config {
      enabled = false
    }
  }

  workload_identity_config {
    workload_pool = "${var.project_id}.svc.id.goog"
  }

  depends_on = [google_compute_router_nat.this]
}

resource "google_container_node_pool" "primary" {
  project    = var.project_id
  name       = "primary"
  cluster    = google_container_cluster.this.name
  location   = google_container_cluster.this.location
  node_count = var.nodes_per_zone

  # New pools inherit the control plane. Avoid pinning auto-upgraded workers.
  version = var.upgrade_workers ? google_container_cluster.this.min_master_version : null

  management {
    auto_repair  = true
    auto_upgrade = true
  }

  node_config {
    machine_type    = var.machine_type
    service_account = var.node_service_account
    oauth_scopes    = ["https://www.googleapis.com/auth/cloud-platform"]

    workload_metadata_config {
      mode = "GKE_METADATA"
    }

    # Changing these replaces the pool, so unlock keeps the live values.
    dynamic "shielded_instance_config" {
      for_each = var.preserve_dataplane_on_unlock ? [] : [true]
      content {
        enable_secure_boot          = true
        enable_integrity_monitoring = true
      }
    }
  }
}
