output "github_variables" {
  description = "Non-secret repository variables for the deployment workflow."
  value = {
    GCP_PROJECT_ID                 = var.project_id
    GKE_REGION                     = var.region
    GKE_CLUSTER_NAME               = var.cluster_name
    TF_STATE_BUCKET                = google_storage_bucket.state.name
    GCP_WORKLOAD_IDENTITY_PROVIDER = google_iam_workload_identity_pool_provider.github.name
    GCP_PLAN_SERVICE_ACCOUNT       = google_service_account.github["terraform-plan"].email
    GCP_TERRAFORM_SERVICE_ACCOUNT  = google_service_account.github["terraform-apply"].email
    GCP_POLICY_SERVICE_ACCOUNT     = google_service_account.github["kubernetes-deployer"].email
    GKE_NODE_SERVICE_ACCOUNT       = google_service_account.nodes.email
  }
}
