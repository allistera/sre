# Mock every provider configuration so tests never call Google Cloud.
mock_provider "google" {
  alias = "billing"
}

mock_provider "google" {
  mock_data "google_project" {
    defaults = {
      number = "123456789"
    }
  }

  mock_resource "google_iam_workload_identity_pool" {
    defaults = {
      name = "projects/123456789/locations/global/workloadIdentityPools/sre-github"
    }
  }
}

override_resource {
  target = google_service_account.github["terraform-plan"]
  values = {
    name  = "projects/example-sre-project/serviceAccounts/terraform-plan@example-sre-project.iam.gserviceaccount.com"
    email = "terraform-plan@example-sre-project.iam.gserviceaccount.com"
  }
}

override_resource {
  target = google_service_account.github["terraform-apply"]
  values = {
    name  = "projects/example-sre-project/serviceAccounts/terraform-apply@example-sre-project.iam.gserviceaccount.com"
    email = "terraform-apply@example-sre-project.iam.gserviceaccount.com"
  }
}

override_resource {
  target = google_service_account.github["kubernetes-deployer"]
  values = {
    name  = "projects/example-sre-project/serviceAccounts/kubernetes-deployer@example-sre-project.iam.gserviceaccount.com"
    email = "kubernetes-deployer@example-sre-project.iam.gserviceaccount.com"
  }
}

override_resource {
  target = google_service_account.nodes
  values = {
    name  = "projects/example-sre-project/serviceAccounts/sre-cluster-node@example-sre-project.iam.gserviceaccount.com"
    email = "sre-cluster-node@example-sre-project.iam.gserviceaccount.com"
  }
}

variables {
  project_id      = "example-sre-project"
  billing_account = "012345-6789AB-CDEF01"
}

run "private_state" {
  command = plan

  assert {
    condition = (
      google_storage_bucket.state.public_access_prevention == "enforced" &&
      google_storage_bucket.state.uniform_bucket_level_access &&
      google_storage_bucket.state.versioning[0].enabled &&
      one(google_storage_bucket.state.lifecycle_rule[0].action).type == "Delete" &&
      one(google_storage_bucket.state.lifecycle_rule[0].condition).days_since_noncurrent_time == 90 &&
      one(google_storage_bucket.state.lifecycle_rule[0].condition).num_newer_versions == 10 &&
      one(google_storage_bucket.state.lifecycle_rule[0].condition).with_state == "ARCHIVED" &&
      !google_storage_bucket.state.force_destroy &&
      google_storage_bucket.state.deletion_policy == "PREVENT"
    )
    error_message = "The state bucket must be private, protected, versioned and expire old noncurrent versions."
  }

  assert {
    condition = (
      google_storage_bucket_iam_member.state["terraform-plan"].role == "roles/storage.objectViewer" &&
      google_storage_bucket_iam_member.state["terraform-apply"].role == "roles/storage.objectAdmin" &&
      endswith(google_storage_bucket_iam_member.lock.condition[0].expression, "/gke/example-sre-project/sre-cluster/default.tflock'")
    )
    error_message = "Plan may write only the default workspace lock."
  }
}

run "managed_services" {
  command = plan

  assert {
    condition = alltrue([for service in ["certificatemanager", "cloudtrace", "dns", "logging", "monitoring", "secretmanager", "telemetry"] :
      !google_project_service.required["${service}.googleapis.com"].disable_on_destroy
    ])
    error_message = "Keep the connectivity, Secret Manager and observability APIs enabled."
  }

  assert {
    condition = (
      google_project_iam_member.external_dns.role == "roles/dns.reader" &&
      google_project_iam_member.external_dns.member == "principal://iam.googleapis.com/projects/123456789/locations/global/workloadIdentityPools/example-sre-project.svc.id.goog/subject/ns/external-dns/sa/external-dns"
    )
    error_message = "ExternalDNS requires read-only Cloud DNS access through its Kubernetes service account."
  }

  assert {
    condition = (
      google_billing_budget.monthly.billing_account == var.billing_account &&
      one(google_billing_budget.monthly.budget_filter[0].projects) == "projects/123456789" &&
      google_billing_budget.monthly.budget_filter[0].calendar_period == "MONTH" &&
      google_billing_budget.monthly.amount[0].specified_amount[0].currency_code == "GBP" &&
      google_billing_budget.monthly.amount[0].specified_amount[0].units == "100" &&
      join(",", [for rule in google_billing_budget.monthly.threshold_rules :
        "${rule.threshold_percent}:${rule.spend_basis}"
      ]) == "0.5:CURRENT_SPEND,0.9:CURRENT_SPEND,1:CURRENT_SPEND,1:FORECASTED_SPEND" &&
      !google_project_service.required["billingbudgets.googleapis.com"].disable_on_destroy
    )
    error_message = "Alert at 50%, 90% and 100% of actual spend and at 100% of forecast spend for this project only."
  }
}

run "reject_invalid_budget" {
  command = plan

  variables {
    billing_account    = "billingAccounts/012345-6789AB-CDEF01"
    monthly_budget_gbp = 0
  }

  expect_failures = [var.billing_account, var.monthly_budget_gbp]
}

run "isolated_identities" {
  command = apply

  assert {
    condition = (
      length(google_service_account_iam_member.federation) == 3 &&
      alltrue([for name, binding in google_service_account_iam_member.federation :
        binding.role == "roles/iam.workloadIdentityUser" &&
        binding.service_account_id == google_service_account.github[name].name &&
        binding.member == "principalSet://iam.googleapis.com/projects/123456789/locations/global/workloadIdentityPools/sre-github/attribute.environment/${name}"
      ])
    )
    error_message = "Each GitHub environment must map to its own service account."
  }

  assert {
    condition = (
      google_iam_workload_identity_pool_provider.github.attribute_mapping["attribute.environment"] == "assertion.environment" &&
      alltrue([for restriction in [
        "assertion.repository_owner_id == '80728'",
        "assertion.repository_id == '1503518526'",
        "assertion.ref == 'refs/heads/main'",
        "kubernetes-deployment.yml@refs/heads/main",
        "assertion.event_name == 'schedule' && assertion.environment == 'terraform-plan'",
        "assertion.event_name == 'workflow_dispatch' && assertion.actor_id == '80728'",
      ] : strcontains(google_iam_workload_identity_pool_provider.github.attribute_condition, restriction)])
    )
    error_message = "OIDC must be limited to the deployment workflow and allowed events."
  }

  assert {
    condition = (
      google_service_account_iam_member.attach_nodes.service_account_id == google_service_account.nodes.name &&
      google_service_account_iam_member.attach_nodes.member == "serviceAccount:${google_service_account.github["terraform-apply"].email}" &&
      google_project_iam_member.nodes.role == "roles/container.defaultNodeServiceAccount" &&
      length(output.github_variables) == 9
    )
    error_message = "Apply must be able to attach the dedicated node account."
  }
}
