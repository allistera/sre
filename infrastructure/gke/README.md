# GKE Standard cluster

This directory is the cluster Terraform root. For automated provisioning
and policy deployment, see the [repository guide](../../README.md).

## Requirements and costs

Complete the [Google Cloud bootstrap](../bootstrap/README.md)
first. It enables the APIs and owns IAM and the worker service account.
Use Terraform 1.7 or newer and Application Default Credentials. The cluster
provisioner manages networking and GKE and must be allowed to attach the
bootstrapped node identity.

The cluster uses the Regular release channel and a separately managed
`primary` pool. Creating it without a default pool requires
[GKE 1.36.4-gke.1469000 or later](https://registry.terraform.io/providers/hashicorp/google/8.12.0/docs/resources/container_cluster#initial_node_count).
The pool defaults to one `e2-medium` worker per zone, normally three workers
across the [regional cluster](https://docs.cloud.google.com/kubernetes-engine/docs/concepts/regional-clusters).
Review `nodes_per_zone` and `machine_type` before applying. Worker VMs incur
charges while idle. The pool uses automatic repairs and upgrades, a fixed
node count and Workload Identity Federation for GKE.

Each [shared-core e2-medium](https://docs.cloud.google.com/compute/docs/general-purpose-machines#e2-shared-core)
has 4 GB of memory.
[GKE reserves part of each node](https://docs.cloud.google.com/kubernetes-engine/docs/concepts/plan-node-sizes)
for system components. Check for pending Pods, evictions and OOM kills during
Argo CD, Kyverno and Prometheus startup.
GitHub Actions uses the Terraform default.
Existing local `terraform.tfvars` overrides take precedence for local runs.

The module creates a dedicated VPC, a subnet with Private Google Access,
a Cloud Router and Cloud NAT for outbound connections from private nodes.
The subnet uses `10.0.0.0/20` for nodes, `10.4.0.0/14` for Pods and
`10.8.0.0/20` for Services. The control plane uses `172.16.0.0/28`.
Check for overlap before connecting other networks.
The [node service account](https://docs.cloud.google.com/kubernetes-engine/docs/how-to/service-accounts)
gets `roles/container.defaultNodeServiceAccount`. Grant repository-level read
access separately if workloads pull private images.

## Provision locally

For an existing GitHub Actions cluster, [connect to its shared state](#teardown)
before planning any changes. The following commands use local state by default.

Run from `infrastructure/gke/`. Use the project ID, worker email, region and
cluster name from the bootstrap outputs. Use a name unique in the project
because the VPC and node identity also use it.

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
network usage can incur charges. Protect local state and plan files.

## Connect and inspect applications locally

Start this stage only after a successful apply. Install the Google Cloud CLI,
`gke-gcloud-auth-plugin` and `kubectl`. Use an identity with permission
to connect, check readiness and read the Argo CD applications. The [control plane](https://docs.cloud.google.com/kubernetes-engine/docs/how-to/latest/network-isolation)
accepts authenticated DNS access and disables direct IP access.

Run these commands from the Terraform root with a dedicated kubeconfig.

```sh
gcloud container clusters get-credentials \
  "$(terraform output -raw cluster_name)" \
  --project="$(terraform output -raw project_id)" \
  --region="$(terraform output -raw location)" \
  --dns-endpoint &&
kubectl get --raw=/readyz &&
kubectl wait --for=condition=Ready nodes \
  -l cloud.google.com/gke-nodepool=primary --timeout=5m
```

Stop if the readiness check fails. After the
[manual bootstrap](../../docs/deployment.md#deploy-from-github-actions),
inspect the
deployed revision and controller status with the same kubeconfig.

```sh
kubectl -n argocd get applications.argoproj.io
kubectl -n kyverno get deployments
kubectl -n monitoring get deployments,prometheus
kubectl -n default get prometheusrules
```

Deploy changes through the workflow so Argo CD retains ownership of policies.

Scope admission rules to application namespaces and test with compliant and
non-compliant workloads before expanding enforcement. Native
[ValidatingAdmissionPolicy](https://kubernetes.io/docs/reference/access-authn-authz/validating-admission-policy/)
rules need bindings. When testing missing CPU and memory requests, also
test limits alone, since Kubernetes can copy a limit into a missing request.

## Teardown

Prefer the [approved teardown workflow](../../docs/deployment.md#drift-and-teardown).
For manual recovery, remove policy resources and workloads first.
For a cluster created by the workflow, copy `backend.tf.example` to
`backend.tf` in a clean checkout, then
initialise the same state before making changes.

```sh
terraform init -backend-config="bucket=$TF_STATE_BUCKET" \
  -backend-config="prefix=gke/$GCP_PROJECT_ID/$GKE_CLUSTER_NAME"
```

Use matching project, region and cluster name values in `terraform.tfvars`.
Set `deletion_protection = false` and apply that change before running
`terraform destroy`. This removes the cluster and network. Keep the separate
bootstrap root and state bucket intact.
