resource "google_iam_workload_identity_pool" "github" {
  project                   = var.project_id
  workload_identity_pool_id = "sre-github"
  display_name              = "allistera/sre"
  depends_on                = [google_project_service.required]
}

resource "google_iam_workload_identity_pool_provider" "github" {
  project                            = var.project_id
  workload_identity_pool_id          = google_iam_workload_identity_pool.github.workload_identity_pool_id
  workload_identity_pool_provider_id = "github-actions"

  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }

  attribute_mapping = {
    "google.subject"        = "assertion.sub"
    "attribute.environment" = "assertion.environment"
  }

  # Only this workflow on main may exchange tokens. Schedules can only plan.
  attribute_condition = <<-CEL
    assertion.repository_owner_id == '${var.github_owner_id}' &&
    assertion.repository_id == '${var.github_repository_id}' &&
    assertion.ref == 'refs/heads/main' &&
    assertion.workflow_ref == '${var.github_repository}/.github/workflows/kubernetes-deployment.yml@refs/heads/main' &&
    ((assertion.event_name == 'workflow_dispatch' && assertion.actor_id == '${var.github_owner_id}') ||
     (assertion.event_name == 'schedule' && assertion.environment == 'terraform-plan'))
  CEL
}

resource "google_service_account_iam_member" "federation" {
  for_each           = local.environments
  service_account_id = google_service_account.github[each.key].name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/${google_iam_workload_identity_pool.github.name}/attribute.environment/${each.key}"
}
