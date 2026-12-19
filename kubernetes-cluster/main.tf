resource "google_service_account" "nodes" {
  project      = var.project_id
  account_id   = "${var.cluster_name}-node"
  display_name = "GKE nodes for ${var.cluster_name}"
}

resource "google_project_iam_member" "nodes" {
  project = var.project_id
  role    = "roles/container.defaultNodeServiceAccount"
  member  = "serviceAccount:${google_service_account.nodes.email}"
}

resource "google_container_cluster" "this" {
  project             = var.project_id
  name                = var.cluster_name
  location            = var.region
  enable_autopilot    = false
  initial_node_count  = 0
  deletion_protection = var.deletion_protection

  release_channel {
    channel = "REGULAR"
  }

  network         = google_compute_network.this.self_link
  subnetwork      = google_compute_subnetwork.this.self_link
  networking_mode = "VPC_NATIVE"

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

  depends_on = [google_project_iam_member.nodes, google_compute_router_nat.this]
}

resource "google_container_node_pool" "primary" {
  project    = var.project_id
  name       = "primary"
  cluster    = google_container_cluster.this.name
  location   = google_container_cluster.this.location
  node_count = var.nodes_per_zone

  management {
    auto_repair  = true
    auto_upgrade = true
  }

  node_config {
    machine_type    = var.machine_type
    service_account = google_service_account.nodes.email
    oauth_scopes    = ["https://www.googleapis.com/auth/cloud-platform"]

    workload_metadata_config {
      mode = "GKE_METADATA"
    }
  }
}
