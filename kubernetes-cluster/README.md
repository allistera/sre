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

Only manual runs proceed to the six deployment stages after both checks pass.
Those stages still print placeholders and make no changes to Google Cloud.

To reproduce the checks locally, run the following from the repository root
with Go, pipx, Terraform 1.17.3 and TFLint 0.66.0 installed.

```bash
shopt -s nullglob
go run github.com/rhysd/actionlint/cmd/actionlint@v1.7.12 .github/workflows/*.{yml,yaml}
pipx run --spec yamllint==1.38.0 yamllint --strict .github/workflows kubernetes-policies
cd kubernetes-cluster
terraform fmt -check -diff -recursive
terraform fmt -check -diff - < terraform.tfvars.example
terraform init -backend=false -input=false -lockfile=readonly
terraform validate
tflint --init
tflint --recursive
```

## 1. Provision the cluster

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

## 2. Connect and deploy policies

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

Stop if the readiness check fails. The current YAML files are placeholders.
Before enabling a policy deployment job, complete these checks.

1. Choose the admission mechanism. Native
   [ValidatingAdmissionPolicy](https://kubernetes.io/docs/reference/access-authn-authz/validating-admission-policy/)
   rules need bindings. For a controller such as Kyverno, install its CRDs and
   wait for the controller to become ready first. Checking whether a separate
   PodDisruptionBudget selects a workload needs a cross-resource check.
2. Target application namespaces. Test missing CPU and memory requests with
   fixtures that omit both requests and limits. Also test limits alone, since
   Kubernetes can copy a limit into a missing request.
3. Render only `resources/`, `reliability/` and `supply-chain/` under
   `../kubernetes-policies/`. Fail on empty output or missing expected rules.
   Run a server-side dry run, then apply to a test namespace or scope the
   policy bindings to it. Verify admission with compliant and non-compliant
   fixtures before expanding enforcement. Never include `tests/` in a rollout.
4. Deploy `monitoring/` separately once the alert format and its supporting
   controller or monitoring service are available.

## Teardown

Remove policy resources and workloads first. Set `deletion_protection = false`
in `terraform.tfvars` and apply that change before running `terraform destroy`.
