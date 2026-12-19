# GKE cluster and Kubernetes policies

The [deployment workflow](.github/workflows/kubernetes-deployment.yml) provisions
one regional GKE Standard cluster, waits for the API and primary nodes, then
applies the policies. Only a manual run can change Google Cloud resources.

| Directory | Contents |
| --- | --- |
| [kubernetes-cluster/](kubernetes-cluster/) | Terraform, cluster defaults, local setup and teardown |
| [kubernetes-policies/](kubernetes-policies/) | Deployable admission policies and monitoring manifests |
| [tests/kubernetes-policies/](tests/kubernetes-policies/) | Workload fixtures excluded from deployment |

## Deploy from GitHub Actions

1. Review the [cluster requirements and costs](kubernetes-cluster/README.md).
   The workflow uses the default node pool settings.
2. Add Kubernetes manifests under `kubernetes-policies/`. The workflow skips
   empty files and stops before provisioning if none contain a manifest.
3. Configure the repository variables below. Restrict Workload Identity
   Federation to this repository and its trusted deployment branch. Allow
   the workflow to impersonate both service accounts.
4. Under **Actions**, choose **Kubernetes lint and deployment** and select
   **Run workflow** on `main`. This applies the plan without further approval.

| Variable | Value |
| --- | --- |
| `GCP_PROJECT_ID` | Target Google Cloud project ID |
| `GKE_REGION` | Regional location, such as `europe-west2` |
| `GKE_CLUSTER_NAME` | Cluster name, such as `sre-cluster` |
| `TF_STATE_BUCKET` | Existing private GCS bucket name without `gs://` |
| `GCP_WORKLOAD_IDENTITY_PROVIDER` | Full Workload Identity Federation provider resource name |
| `GCP_TERRAFORM_SERVICE_ACCOUNT` | Provisioner service account email |
| `GCP_POLICY_SERVICE_ACCOUNT` | Policy deployer service account email |

Grant the provisioner access to the state bucket and the permissions in
the cluster guide. The deployer needs access to the cluster, permission to
check readiness and list and watch nodes, and rights to apply the manifests.

Terraform keeps state under `gke/<project-id>/<cluster-name>` in the bucket.
Reuse the same bucket and prefix for retries. Plans containing deletions or
replacements stop before apply.

The [policy script](.github/scripts/apply_policies.py) runs a server-side dry
run of every non-empty `.yaml` file under `kubernetes-policies/`, including
nested directories. The full dry run must pass before any file is applied.
Required namespaces, controllers and custom resource definitions must already
exist. A failed apply can leave some objects deployed and the cluster running.
Removing a file does not delete its resources.

## Checks

Pull requests, pushes to `main` and manual runs check workflow syntax, YAML
and Terraform. The Python tests mock `kubectl` and the Terraform tests mock
Google Cloud. Neither suite verifies admission on a live cluster.

Run the lint checks from the repository root with Bash, Go, pipx,
Terraform 1.17.3 and TFLint 0.66.0.

```bash
shopt -s nullglob
go run github.com/rhysd/actionlint/cmd/actionlint@v1.7.12 .github/workflows/*.{yml,yaml}
pipx run --spec yamllint==1.38.0 yamllint --strict .github/workflows kubernetes-policies tests/kubernetes-policies
cd kubernetes-cluster
terraform fmt -check -diff -recursive
terraform fmt -check -diff - < terraform.tfvars.example
terraform fmt -check -diff - < backend.tf.example
terraform init -backend=false -input=false -lockfile=readonly
terraform validate
tflint --init
tflint --recursive
```
