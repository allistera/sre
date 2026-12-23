provider "google" {
  project = var.project_id
}

resource "google_project_service" "required" {
  for_each = toset([
    "billingbudgets.googleapis.com",
    "certificatemanager.googleapis.com",
    "cloudresourcemanager.googleapis.com",
    "cloudtrace.googleapis.com",
    "compute.googleapis.com",
    "container.googleapis.com",
    "dns.googleapis.com",
    "iam.googleapis.com",
    "iamcredentials.googleapis.com",
    "logging.googleapis.com",
    "monitoring.googleapis.com",
    "secretmanager.googleapis.com",
    "storage.googleapis.com",
    "sts.googleapis.com",
    "telemetry.googleapis.com",
  ])
  project            = var.project_id
  service            = each.key
  disable_on_destroy = false
}

resource "google_storage_bucket" "state" {
  project                     = var.project_id
  name                        = "${var.project_id}-sre-state"
  location                    = var.region
  public_access_prevention    = "enforced"
  uniform_bucket_level_access = true
  force_destroy               = false
  deletion_policy             = "PREVENT"

  versioning {
    enabled = true
  }

  lifecycle_rule {
    condition {
      days_since_noncurrent_time = 90
      num_newer_versions         = 10
      with_state                 = "ARCHIVED"
    }
    action {
      type = "Delete"
    }
  }

  lifecycle {
    prevent_destroy = true
  }

  depends_on = [google_project_service.required]
}

resource "google_storage_bucket_iam_member" "state" {
  for_each = {
    terraform-plan  = "roles/storage.objectViewer"
    terraform-apply = "roles/storage.objectAdmin"
  }
  bucket = google_storage_bucket.state.name
  role   = each.value
  member = "serviceAccount:${google_service_account.github[each.key].email}"
}

# Plan can acquire and release the backend lock but cannot overwrite state.
resource "google_storage_bucket_iam_member" "lock" {
  bucket = google_storage_bucket.state.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.github["terraform-plan"].email}"

  condition {
    title      = "OnlyTerraformLock"
    expression = "resource.name == 'projects/_/buckets/${google_storage_bucket.state.name}/objects/gke/${var.project_id}/${var.cluster_name}/default.tflock'"
  }
}
