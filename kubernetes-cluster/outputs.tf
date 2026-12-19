output "project_id" {
  description = "Google Cloud project containing the cluster."
  value       = google_container_cluster.this.project
}

output "cluster_name" {
  description = "Name of the GKE Standard cluster."
  value       = google_container_cluster.this.name
}

output "location" {
  description = "Google Cloud region of the cluster."
  value       = google_container_cluster.this.location
}

output "node_service_account" {
  description = "Node identity to grant read access to private image repositories if needed."
  value       = google_service_account.nodes.email
}
