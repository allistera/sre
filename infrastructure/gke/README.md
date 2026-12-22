# GKE Standard cluster

This directory is the cluster Terraform root. For automated provisioning
and policy deployment, see the [repository guide](../../README.md).

## Requirements and costs

Complete the [Google Cloud bootstrap](../bootstrap/README.md)
first. It enables the APIs and owns IAM and the worker service account.
Use Terraform 1.17 and Application Default Credentials. The cluster
provisioner manages networking and GKE and must be allowed to attach the
bootstrapped node identity.

The cluster uses the Regular release channel and a separately managed
`primary` pool. Creating it without a default pool requires
[GKE 1.36.4-gke.1469000 or later](https://registry.terraform.io/providers/hashicorp/google/8.12.0/docs/resources/container_cluster#initial_node_count).
The pool defaults to one `e2-standard-2` worker per zone, normally three workers
across the [regional cluster](https://docs.cloud.google.com/kubernetes-engine/docs/concepts/regional-clusters).
Review `nodes_per_zone` and `machine_type` before applying. Worker VMs incur
charges while idle. The pool uses automatic repairs and upgrades, a fixed
node count and Workload Identity Federation for GKE.
Workers are Shielded nodes with secure boot and integrity monitoring.

Each `e2-standard-2` has two vCPUs and 8 GB of memory. The larger pool
leaves room for managed collectors, the CSI driver and application Pods.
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

## Cost allocation and security posture

[GKE cost allocation][cost-allocation] adds namespace and label detail,
including the `cost-centre` label, to the Cloud Billing export. Enable a
detailed billing export to BigQuery to query it. The setting adds no charge.

The [security posture dashboard][posture] audits workload configuration
at the Standard tier, without charge. GKE removed workload vulnerability
scanning, so it is disabled. Kyverno checks manifests at admission, and
the dashboard reviews running workloads.

Secure boot and integrity monitoring can only be set when a pool is
created. On a pool created before this setting, the plan replaces the
workers, and the apply review rejects it. Destroy and recreate the cluster
to adopt them. Unlock keeps the live settings, so teardown still works.

[cost-allocation]: https://docs.cloud.google.com/kubernetes-engine/docs/how-to/cost-allocations
[posture]: https://docs.cloud.google.com/kubernetes-engine/docs/concepts/about-security-posture-dashboard

## Kubernetes version

The reviewed minimum is `1.37.3-gke.1094000` on the Regular channel.
Before a future deployment, check that the version is still offered in the
target region. GKE retires older patch builds. If necessary, review the
[Regular release notes][regular] and [GKE upgrade guide][upgrades] and
update `kubernetes_version` and its tests before planning. Keep the schema
version in `scripts/validate_apps.py` on the corresponding Kubernetes minor.

```sh
gcloud container get-server-config --project="$GCP_PROJECT_ID" \
  --region="$GKE_REGION" --format=json |
  jq -r '.channels[] | select(.channel == "REGULAR") | .validVersions[]'
```

New pools inherit the control plane version. For existing pools the
[workflow planner](../../scripts/cluster_plan.py) checks the refreshed
worker version and regenerates the plan with `upgrade_workers=true` only
when the workers are behind the minimum. The final plan includes the
worker resize and version change under the same approval. The provider
can perform separate rolling updates for these changes. Allow time and
surge capacity for both. Automatic upgrades remain enabled.

When planning locally, set `-var=upgrade_workers=true` for that plan only
if the existing workers are below the target. Do not persist that flag in
`terraform.tfvars`. Verify the control plane with `kubectl version` and
all worker versions and readiness with `kubectl get nodes` after rollout.

[regular]: https://docs.cloud.google.com/kubernetes-engine/docs/release-notes-regular
[upgrades]: https://docs.cloud.google.com/kubernetes-engine/docs/how-to/upgrading-a-cluster

## Secret Manager

The [GKE Secret Manager add-on][csi] mounts secrets through the managed
CSI driver using workload identity. To consume a secret, grant the
specific workload access on that secret and configure its
`SecretProviderClass` and volume. No secret values are stored in Git.
Grafana and Alertmanager still use their existing Kubernetes Secrets.

[csi]: https://docs.cloud.google.com/secret-manager/docs/secret-manager-managed-csi-component

## Gateway API and managed observability

GKE manages the [Standard Gateway API channel][gateway]. The deployment
workflow waits for the Gateway API resources and an accepted GatewayClass,
then installs the [pinned ExternalDNS chart][dns] with Helm. ExternalDNS
previews Cloud DNS records for HTTPRoutes with `--dry-run` and a read-only
identity. No Gateway, load balancer, DNS zone, record or certificate is
created. Certificate Manager is a Google Cloud API. Issuing a certificate
requires a domain and a separate [TLS configuration][tls].

Cloud Logging collects system and workload logs. Cloud Monitoring and
[Managed Service for Prometheus][observability] collect system and
Kubernetes metrics alongside the in-cluster Prometheus and Grafana stack.
The managed collector uses its own discovery resources. It does not
automatically copy the in-cluster ServiceMonitors. Review ingestion costs
before adding more targets.

[GKE managed OpenTelemetry][otel] provides the collector and
instrumentation components. Applications opt in separately. For OTLP
over HTTP, the in-cluster endpoint is
`http://opentelemetry-collector.gke-managed-otel.svc.cluster.local:4318`.
The sample continues to expose Prometheus metrics. The deployment does
not inject SDKs into workloads or open their egress.

[otel]: https://docs.cloud.google.com/kubernetes-engine/docs/how-to/managed-otel-gke

After connecting, check the managed classes, controller and collectors.
Expect an accepted GKE GatewayClass, a ready ExternalDNS deployment and a
ready logging, metrics and Prometheus collector on each worker.

```sh
kubectl get csidriver secrets-store-gke.csi.k8s.io
kubectl -n gke-managed-otel get service opentelemetry-collector
kubectl get gatewayclasses
kubectl -n external-dns get deployment external-dns
kubectl -n external-dns logs deployment/external-dns --tail=10
kubectl -n kube-system get daemonsets fluentbit-gke gke-metrics-agent
kubectl -n gmp-system get daemonset collector
gcloud certificate-manager certificates list \
  --project="$(terraform output -raw project_id)"
```

[gateway]: https://docs.cloud.google.com/kubernetes-engine/docs/how-to/deploying-gateways
[dns]: ../../platform/external-dns/
[tls]: https://docs.cloud.google.com/kubernetes-engine/docs/how-to/secure-gateway
[observability]: https://docs.cloud.google.com/kubernetes-engine/docs/concepts/observability

## Dataplane V2

New clusters use [GKE Dataplane V2][dpv2] (`ADVANCED_DATAPATH`), which
enforces Kubernetes NetworkPolicies by default. Review existing policies
before rollout. Do not enable the separate Calico add-on.

For a legacy cluster, Terraform plans replacement. The deployment workflow
rejects that plan and drift checks flag the difference. Keep deletion
protection enabled. Terraform cannot perform an in-place migration.

For an existing VPC-native cluster, review Google's [migration guide][migrate]
and schedule a maintenance window. The preview migration recreates nodes.
Check eligibility and Pod IP capacity, inventory NetworkPolicies and arrange
their removal and restoration before proceeding. After migration, confirm
`networkConfig.datapathProvider` is `ADVANCED_DATAPATH` and verify that
`kubectl -n kube-system get daemonset anetd` shows a ready Pod on every
node. Restore policies, verify application traffic and run a fresh plan
to confirm the cluster no longer needs replacement.

[dpv2]: https://docs.cloud.google.com/kubernetes-engine/docs/concepts/dataplane-v2
[migrate]: https://docs.cloud.google.com/kubernetes-engine/docs/how-to/migrate-dataplane-v2

### Inspect network flows with Hubble

Terraform enables the [GKE-managed Hubble relay][hubble] for live flows.
The separate Dataplane V2 metrics export stays disabled. After connecting
to the cluster, use the bundled CLI to check that all workers are connected
and inspect recent traffic in the sample namespace.

```sh
kubectl -n gke-managed-dpv2-observability exec deployment/hubble-relay \
  -c hubble-cli -- hubble status
kubectl -n gke-managed-dpv2-observability exec deployment/hubble-relay \
  -c hubble-cli -- hubble observe --namespace default --last 20
```

Use `--follow` to stream flows. Keep workload names and addresses private.

[hubble]: https://docs.cloud.google.com/kubernetes-engine/docs/how-to/configure-dpv2-observability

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
Set `deletion_protection = false` and `preserve_dataplane_on_unlock = true`
for the unlock plan only. Match `machine_type` and `enable_secret_manager`
to the deployed settings. Use the recorded `min_master_version` for
`kubernetes_version`, or `""` if unset. Leave `upgrade_workers` false.
Verify that only deletion protection changes, then apply the reviewed
plan before running `terraform destroy`. This removes the cluster and
network. Keep the separate bootstrap root and state bucket intact.
