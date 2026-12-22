# Google Cloud bootstrap

Run this Terraform root from a trusted checkout as the project operator.
It owns API enablement, IAM, the worker identity, GitHub federation and the
private, versioned cluster state bucket. The deployment jobs never run this
root. Use a dedicated billing-enabled project and review the
[cluster costs](../gke/README.md#requirements-and-costs).

The bootstrap enables the Cloud Billing Budget API, Cloud DNS, Certificate
Manager, Secret Manager, Cloud Logging, Cloud Monitoring, Cloud Trace and
the Telemetry API.
Existing projects must review and apply the bootstrap plan for any missing
APIs before the cluster rollout. No application receives project-wide
secret access.

The `external-dns` ServiceAccount in the
`external-dns` namespace uses Workload Identity Federation for GKE with
`roles/dns.reader` on this project. Clusters sharing the project's workload
identity pool share that identity for the same namespace and account name.
Reserve both names for this controller. No service account key is needed.

## Trust and permissions

GitHub issues short-lived OIDC tokens. The [federation configuration](workload-identity.tf)
checks the numeric repository and owner IDs for `allistera/sre`, the deployment
workflow path and `refs/heads/main`. Manual runs require user ID `80728`.
Schedules can use only `terraform-plan`. Each identity trusts only its matching
environment in the dedicated pool. Keep this pool exclusive to this provider.
See [Google's deployment pipeline guide](https://docs.cloud.google.com/iam/docs/workload-identity-federation-with-deployment-pipelines).

- `terraform-plan` can read cluster, network and state data. It can write
  only the default workspace lock.
- `terraform-apply` administers networks, clusters and state objects and
  can attach the dedicated worker account.
- `kubernetes-deployer` uses Kubernetes Engine Admin for bootstrap, RBAC,
  CRDs, dry runs and Argo CD port forwarding.
- `<cluster>-node` has the GKE default node service account role and no
  GitHub binding.

The deployer role is powerful across the project, including cluster management.
Use a dedicated project. Neither the cluster root nor the workflow accounts
need project IAM administration. Treat edits to the workflow, bootstrap and
App of Apps definitions as privileged changes.

In **Settings → Environments**, restrict all three workflow environments to
the branch `main` using a custom branch policy and disable administrator
bypass on all three. Only `terraform-apply` requires approval. Set `allistera`
as its sole reviewer and allow self-review for this single-owner project.
Leave `terraform-plan` and `kubernetes-deployer` without required reviewers.
For an existing setup, remove the required reviewer from `kubernetes-deployer`
so Argo CD bootstrap and sync run automatically after a successful `apply`.
The configuration helper checks these settings before publishing variables.

## First setup

Use Terraform 1.17.3, the Google Cloud CLI, GitHub CLI, Bash and jq. Authenticate
the CLIs as the project operator and repository administrator. The operator
must be able to enable services, create service accounts, manage IAM bindings
and workload identity pools, create and manage the state bucket, and initialise
state objects. Use Application Default Credentials. Keep bootstrap state
in a private, backed-up operator workspace outside CI. It defaults to a local
file in this directory. Protect backups separately from cluster state.

For an existing deployment, follow the migration notes below first.
Run these commands from this directory.

```bash
export PROJECT_ID="your-project-id"
gcloud auth application-default login
gcloud services enable serviceusage.googleapis.com \
  cloudresourcemanager.googleapis.com --project="$PROJECT_ID"
cp -n terraform.tfvars.example terraform.tfvars
```

Set `project_id` in `terraform.tfvars` to the same project. Review the region
and cluster name before creating the bucket. Keep them stable for retries.
Set `billing_account` to the project's billing account ID and review
`monthly_budget_gbp`.

```bash
terraform init -input=false -lockfile=readonly
terraform plan -out=bootstrap.tfplan
terraform apply bootstrap.tfplan
bash configure-github.sh
```

Review the saved plan before applying. The helper uses the operator's GCS
access to initialise the default workspace at `gke/<project-id>/<cluster-name>`.
It publishes only the nine non-secret [repository variables](outputs.tf) and
checks each one. Re-run the helper after IAM propagation if necessary. No
service account keys or static cloud tokens are required in GitHub.
Start with a manual [plan](../../docs/deployment.md#deploy-from-github-actions).

## Spend budget

The bootstrap creates a Cloud Billing budget for this project only. It
alerts at 50%, 90% and 100% of actual monthly spend and when forecast spend
reaches 100%. Billing account administrators and users receive the
default emails. A budget does not cap spending.

The budget counts actual charges, so it also catches disks, NAT and load
balancers that outlive the cluster. It is separate from the plan estimate.
Keep `MONTHLY_BUDGET_GBP` in GitHub equal to `monthly_budget_gbp`.

The operator needs `roles/billing.costsManager` or Billing Account
Administrator on the billing account. The amount is in pounds, so the
billing account must bill in GBP. The Budget API uses this project for
quota, so the operator also needs `serviceusage.services.use` here.

## Existing state

Pause deployments and make secure state backups first. Preserve the existing
cluster state bucket and prefix. If adopting an existing bucket, check its
name, region and access controls against this configuration and import it
before applying. Migrate state explicitly if the backend location changes.
Changing a repository variable alone can point Terraform at empty state.

For clusters whose worker account and project grant are still managed in
`infrastructure/gke`, use the same cluster name and project ID in both roots.
With bootstrap initialised, import the existing identities into this root.

```bash
export CLUSTER_NAME="sre-cluster"
export NODE_EMAIL="${CLUSTER_NAME}-node@${PROJECT_ID}.iam.gserviceaccount.com"
terraform import google_service_account.nodes \
  "projects/$PROJECT_ID/serviceAccounts/$NODE_EMAIL"
ROLE=roles/container.defaultNodeServiceAccount
terraform import google_project_iam_member.nodes \
  "$PROJECT_ID $ROLE serviceAccount:$NODE_EMAIL"
```

Verify both imports and review the bootstrap plan. In the cluster root,
connect to the original backend and verify both addresses with
`terraform state list`. Only after verifying the imports, run
`terraform state rm google_service_account.nodes google_project_iam_member.nodes`
there to transfer ownership without deleting either object. Set
`node_service_account` to the imported email and check that the cluster plan
has no unexpected deletions or replacements. Retain the bootstrap state and
bucket through cluster teardown.
