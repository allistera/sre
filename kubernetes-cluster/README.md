# GKE cluster and policy rollout

Use this directory as the Terraform root for one regional GKE Standard cluster.
The sibling `../kubernetes-policies/` directory is a separate deployment stage.
Terraform manages Google Cloud resources only.

## Lint checks

The [GitHub Actions workflow](../.github/workflows/kubernetes-deployment.yml)
runs two checks in parallel on pull requests, pushes to `main` and manual runs.

- **Workflows and YAML** uses actionlint for GitHub Actions and strict yamllint
  for workflows, policies, alerts and test fixtures. Empty YAML files pass
  syntax checks. They provide no evidence of policy coverage or enforcement.
- **Terraform** checks formatting, including `terraform.tfvars.example`,
  validates the module with the locked provider and runs TFLint recursively.
  Backend access and Google Cloud credentials are unnecessary.

The YAML job also tests manifest discovery and dry-run failure handling with
a mocked `kubectl`. Only manual runs proceed to Google Cloud after both checks
pass. Pushes and pull requests never provision or deploy.

To reproduce the lint checks locally, run the following from the repository root
with Go, pipx, Terraform 1.17.3 and TFLint 0.66.0 installed.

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

## Manual GitHub Actions deployment

In **Actions**, select **Kubernetes lint and deployment** and **Run workflow**
on `main`. This creates or updates billable infrastructure and applies policies
without a second approval. Review the cluster settings below before dispatch.

Configure these repository variables first.

| Variable | Value |
| --- | --- |
| `GCP_PROJECT_ID` | Target Google Cloud project ID |
| `GKE_REGION` | Regional location, such as `europe-west2` |
| `GKE_CLUSTER_NAME` | Cluster name, such as `sre-cluster` |
| `TF_STATE_BUCKET` | Existing private GCS bucket name without `gs://` |
| `GCP_WORKLOAD_IDENTITY_PROVIDER` | Full Workload Identity Federation provider resource name |
| `GCP_TERRAFORM_SERVICE_ACCOUNT` | Provisioner service account email |
| `GCP_POLICY_SERVICE_ACCOUNT` | Policy deployer service account email |

Restrict federation to this repository and its trusted deployment branch.
Allow the workflow to impersonate each account. Grant the provisioner access
to state objects and the permissions listed below. The deployer needs GKE
access, permission to check readiness and list and watch nodes, and rights
to apply the objects in the manifests.

The workflow stops before provisioning if all manifests are empty. Terraform
uses the module defaults for the node pool and stores state under
`gke/<project-id>/<cluster-name>` in the bucket. It rejects plans containing
deletions or replacements. Keep the same bucket and prefix for retries.
If policy deployment fails, the cluster remains running and can incur charges.
Fix the manifests or prerequisites and rerun the workflow.

After a successful apply, a fresh job connects to the cluster identified by
the Terraform outputs. It checks the API and primary nodes, then runs a
server-side dry run of all non-empty `.yaml` files anywhere under
[`kubernetes-policies/`](../kubernetes-policies/), including monitoring.
Only if the whole dry run succeeds does it apply the same files. The apply
itself can partially succeed. Removing a file does not delete its resources.

Use Kubernetes manifests supported by the target cluster. Any required
controllers, custom resource definitions and namespaces must already exist
at dry-run time. This workflow does not install a policy engine or test
admission on live workloads. Keep test fixtures in
[`tests/kubernetes-policies/`](../tests/kubernetes-policies/) outside the
deployment tree.

## 1. Provision the cluster locally

Use Terraform 1.7 or newer and a billing-enabled Google Cloud project. Enable
the Kubernetes Engine, Compute Engine, IAM and Cloud Resource Manager APIs.
Use Application Default Credentials for Terraform. The provisioning identity
needs permissions to manage GKE, networking, a node service account and its
project IAM grant, and to act as that service account.

Run from `kubernetes-cluster/`. Replace the example project ID and review the
region and cluster name before planning. Use a name unique in the project
because the VPC and node identity also use it.

The cluster uses the Regular release channel and a separately managed
`primary` pool. Creating it without a default pool requires
[GKE 1.36.4-gke.1469000 or later](https://registry.terraform.io/providers/hashicorp/google/8.12.0/docs/resources/container_cluster#initial_node_count).
The pool defaults to one `e2-standard-2` worker per zone, normally three workers
across the [regional cluster](https://docs.cloud.google.com/kubernetes-engine/docs/concepts/regional-clusters).
Review `nodes_per_zone` and `machine_type` before applying. Worker VMs incur
charges while idle. The pool uses automatic repairs and upgrades, a fixed
node count and Workload Identity Federation for GKE.

```sh
cp -n terraform.tfvars.example terraform.tfvars
terraform init
terraform fmt -check -recursive
terraform validate
terraform test
terraform plan -out=cluster.tfplan
```

The tests use a mock Google provider and do not provision resources. Review
the plan before running `terraform apply cluster.tfplan`. GKE, Cloud NAT and
network usage can incur charges. State is local by default. Protect state and
plan files, and configure a shared, access-controlled backend before using
separate CI runners.

The module creates a dedicated VPC, a subnet with Private Google Access,
a Cloud Router and Cloud NAT for outbound connections from private nodes.
The subnet uses `10.0.0.0/20` for nodes, `10.4.0.0/14` for Pods and
`10.8.0.0/20` for Services. The control plane uses `172.16.0.0/28`.
Check for overlap before connecting other networks.
The [node service account](https://docs.cloud.google.com/kubernetes-engine/docs/how-to/service-accounts)
gets `roles/container.defaultNodeServiceAccount`. Grant repository-level read
access separately if workloads pull private images.

## 2. Connect and deploy policies locally

Start this stage only after a successful apply. Install the Google Cloud CLI,
`gke-gcloud-auth-plugin` and `kubectl`. Authenticate the policy deployer with
permission to retrieve and connect to the cluster and manage the intended
Kubernetes objects. The [control plane](https://docs.cloud.google.com/kubernetes-engine/docs/how-to/latest/network-isolation)
accepts authenticated DNS access and disables direct IP access.

Run these commands from this Terraform root. In CI, pass only the three
output values to the policy job and use a job-specific kubeconfig.

```sh
gcloud container clusters get-credentials "$(terraform output -raw cluster_name)" \
  --project="$(terraform output -raw project_id)" \
  --region="$(terraform output -raw location)" \
  --dns-endpoint &&
kubectl get --raw=/readyz &&
kubectl wait --for=condition=Ready nodes -l cloud.google.com/gke-nodepool=primary --timeout=5m
```

Stop if the readiness check fails. From the repository root, run
`python3 .github/scripts/apply_policies.py --check-only` to check for
non-empty manifests without contacting the cluster. Verify your current
Kubernetes context, then omit `--check-only` to dry-run and apply.

Scope admission rules to application namespaces and test with compliant and
non-compliant workloads before expanding enforcement. Native
[ValidatingAdmissionPolicy](https://kubernetes.io/docs/reference/access-authn-authz/validating-admission-policy/)
rules need bindings. When testing missing CPU and memory requests, also
test limits alone, since Kubernetes can copy a limit into a missing request.

## Teardown

Remove policy resources and workloads first. For a cluster created by the
workflow, copy `backend.tf.example` to `backend.tf` in a clean checkout, then
initialise the same state before making changes.

```sh
terraform init -backend-config="bucket=$TF_STATE_BUCKET" \
  -backend-config="prefix=gke/$GCP_PROJECT_ID/$GKE_CLUSTER_NAME"
```

Use matching project, region and cluster name values in `terraform.tfvars`.
Set `deletion_protection = false` and apply that change before running
`terraform destroy`.
