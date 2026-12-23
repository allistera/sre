mock_provider "google" {}

variables {
  node_service_account = "sre-cluster-node@example-sre-project.iam.gserviceaccount.com"
  project_id           = "example-sre-project"
  region               = "europe-west2"
  cluster_name         = "sre-cluster"
}

run "regional_standard" {
  command = plan

  assert {
    condition = (
      output.project_id == var.project_id &&
      output.cluster_name == var.cluster_name &&
      output.location == var.region &&
      google_container_cluster.this.release_channel[0].channel == "REGULAR" &&
      google_container_cluster.this.min_master_version == "1.37.3-gke.1094000" &&
      !google_container_cluster.this.enable_autopilot &&
      google_container_cluster.this.initial_node_count == 0 &&
      google_container_cluster.this.deletion_protection
    )
    error_message = "Expected a protected regional Standard cluster without a default node pool."
  }

  assert {
    condition = (
      google_container_node_pool.primary.project == var.project_id &&
      google_container_node_pool.primary.cluster == output.cluster_name &&
      google_container_node_pool.primary.location == output.location &&
      google_container_node_pool.primary.node_count == 1 &&
      google_container_node_pool.primary.node_config[0].machine_type == "e2-standard-2" &&
      google_container_node_pool.primary.management[0].auto_repair &&
      google_container_node_pool.primary.management[0].auto_upgrade
    )
    error_message = "Expected one managed e2-standard-2 worker per zone."
  }

  assert {
    condition = (
      google_container_cluster.this.workload_identity_config[0].workload_pool == "${var.project_id}.svc.id.goog" &&
      google_container_node_pool.primary.node_config[0].service_account == var.node_service_account &&
      google_container_node_pool.primary.node_config[0].workload_metadata_config[0].mode == "GKE_METADATA"
    )
    error_message = "Workload Identity Federation must be enabled for the cluster and node pool."
  }

  assert {
    condition = (
      google_container_cluster.this.private_cluster_config[0].enable_private_nodes &&
      google_container_cluster.this.control_plane_endpoints_config[0].dns_endpoint_config[0].allow_external_traffic &&
      !google_container_cluster.this.control_plane_endpoints_config[0].ip_endpoints_config[0].enabled
    )
    error_message = "Expected private nodes and DNS-only control plane access."
  }

  assert {
    condition = (
      google_container_cluster.this.networking_mode == "VPC_NATIVE" &&
      google_container_cluster.this.datapath_provider == "ADVANCED_DATAPATH" &&
      google_compute_subnetwork.this.region == var.region &&
      google_compute_subnetwork.this.private_ip_google_access &&
      toset([for range in google_compute_subnetwork.this.secondary_ip_range : range.range_name]) == toset([
        google_container_cluster.this.ip_allocation_policy[0].cluster_secondary_range_name,
        google_container_cluster.this.ip_allocation_policy[0].services_secondary_range_name
      ])
    )
    error_message = "The cluster must use Dataplane V2 and the subnet's Pod and Service ranges."
  }
}

run "managed_services" {
  command = plan

  assert {
    condition = (
      google_container_cluster.this.secret_manager_config[0].enabled &&
      google_container_cluster.this.managed_opentelemetry_config[0].scope == "COLLECTION_AND_INSTRUMENTATION_COMPONENTS" &&
      google_container_cluster.this.gateway_api_config[0].channel == "CHANNEL_STANDARD" &&
      google_container_cluster.this.logging_config[0].enable_components == toset(["SYSTEM_COMPONENTS", "WORKLOADS"]) &&
      contains(google_container_cluster.this.monitoring_config[0].enable_components, "SYSTEM_COMPONENTS") &&
      !contains(google_container_cluster.this.monitoring_config[0].enable_components, "DCGM") &&
      google_container_cluster.this.monitoring_config[0].managed_prometheus[0].enabled &&
      google_compute_router_nat.this.log_config[0].enable &&
      google_compute_router_nat.this.log_config[0].filter == "ERRORS_ONLY"
    )
    error_message = "Require Secret Manager, Gateway API, logs, metrics, managed Prometheus and OpenTelemetry."
  }

  assert {
    condition = (
      google_container_cluster.this.monitoring_config[0].advanced_datapath_observability_config[0].enable_relay &&
      !google_container_cluster.this.monitoring_config[0].advanced_datapath_observability_config[0].enable_metrics
    )
    error_message = "Enable the managed Hubble relay and keep Dataplane V2 flow metrics disabled."
  }

  assert {
    condition = (
      google_container_cluster.this.cost_management_config[0].enabled &&
      google_container_cluster.this.security_posture_config[0].mode == "BASIC" &&
      google_container_cluster.this.security_posture_config[0].vulnerability_mode == "VULNERABILITY_DISABLED"
    )
    error_message = "Enable GKE cost allocation and configuration auditing without the removed vulnerability scanning."
  }

  assert {
    condition = (
      google_container_node_pool.primary.node_config[0].shielded_instance_config[0].enable_secure_boot &&
      google_container_node_pool.primary.node_config[0].shielded_instance_config[0].enable_integrity_monitoring
    )
    error_message = "Workers must be Shielded nodes with secure boot and integrity monitoring."
  }
}

run "unlock_keeps_live_settings" {
  command = plan

  variables {
    deletion_protection          = false
    preserve_live_cluster_config = true
  }

  assert {
    condition = (
      length(google_container_cluster.this.cost_management_config) == 0 &&
      length(google_container_cluster.this.security_posture_config) == 0 &&
      length(google_container_node_pool.primary.node_config[0].shielded_instance_config) == 0
    )
    error_message = "Unlock must not set computed blocks that could update the cluster or replace workers."
  }
}

run "combined_upgrade_and_resize" {
  command = plan

  variables {
    upgrade_workers = true
  }

  assert {
    condition = (
      google_container_node_pool.primary.version == google_container_cluster.this.min_master_version &&
      google_container_node_pool.primary.management[0].auto_upgrade &&
      google_container_node_pool.primary.node_config[0].machine_type == "e2-standard-2" &&
      google_container_node_pool.primary.node_count == 1
    )
    error_message = "The upgrade must target the reviewed version and preserve per-zone sizing and automatic upgrades."
  }
}

run "custom_workers" {
  command = plan

  variables {
    machine_type   = "e2-standard-4"
    nodes_per_zone = 2
  }

  assert {
    condition = (
      google_container_node_pool.primary.node_config[0].machine_type == var.machine_type &&
      google_container_node_pool.primary.node_count == var.nodes_per_zone
    )
    error_message = "The primary pool must use the requested worker size and per-zone count."
  }
}

run "allow_teardown" {
  command = plan

  variables {
    deletion_protection = false
  }

  assert {
    condition     = !google_container_cluster.this.deletion_protection
    error_message = "An explicit opt-out must allow cluster deletion."
  }
}

run "reject_invalid_inputs" {
  command = plan

  variables {
    project_id         = ""
    region             = "europe-west2-a"
    kubernetes_version = "1.37"
    cluster_name       = "Invalid_Name"
    machine_type       = ""
    nodes_per_zone     = 0
  }

  expect_failures = [var.project_id, var.region, var.cluster_name, var.machine_type, var.nodes_per_zone, var.kubernetes_version]
}
