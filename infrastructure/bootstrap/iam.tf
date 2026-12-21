locals {
  environments = toset(["terraform-plan", "terraform-apply", "kubernetes-deployer"])
}

resource "google_service_account" "github" {
  for_each     = local.environments
  project      = var.project_id
  account_id   = each.key
  display_name = "allistera/sre ${each.key}"
  depends_on   = [google_project_service.required]
}

resource "google_service_account" "nodes" {
  project      = var.project_id
  account_id   = "${var.cluster_name}-node"
  display_name = "GKE nodes for ${var.cluster_name}"
  depends_on   = [google_project_service.required]
}

data "google_project" "current" {
  project_id = var.project_id
}

resource "google_project_iam_member" "external_dns" {
  project = var.project_id
  role    = "roles/dns.reader"
  member  = "principal://iam.googleapis.com/projects/${data.google_project.current.number}/locations/global/workloadIdentityPools/${var.project_id}.svc.id.goog/subject/ns/external-dns/sa/external-dns"

  depends_on = [google_project_service.required]
}

resource "google_project_iam_member" "nodes" {
  project = var.project_id
  role    = "roles/container.defaultNodeServiceAccount"
  member  = "serviceAccount:${google_service_account.nodes.email}"
}

resource "google_project_iam_member" "github" {
  for_each = {
    "roles/compute.networkViewer"   = "terraform-plan"
    "roles/container.clusterViewer" = "terraform-plan"
    "roles/compute.networkAdmin"    = "terraform-apply"
    "roles/container.clusterAdmin"  = "terraform-apply"
    "roles/container.admin"         = "kubernetes-deployer"
  }
  project = var.project_id
  role    = each.key
  member  = "serviceAccount:${google_service_account.github[each.value].email}"
}

resource "google_service_account_iam_member" "attach_nodes" {
  service_account_id = google_service_account.nodes.name
  role               = "roles/iam.serviceAccountUser"
  member             = "serviceAccount:${google_service_account.github["terraform-apply"].email}"
}
