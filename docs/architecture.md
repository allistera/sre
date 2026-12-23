# Architecture

## Infrastructure and trust

The [bootstrap root](../infrastructure/bootstrap/README.md) owns APIs,
service accounts, Workload Identity Federation and the versioned state
bucket. Operators keep its own state private and backed up separately.
The [GKE root](../infrastructure/gke/README.md) owns the regional cluster,
private worker pool, network and NAT. Its remote state uses the prefix
`gke/<project-id>/<cluster-name>`. Cluster teardown preserves bootstrap.

[CI](../.github/workflows/ci.yml) runs without cloud permissions on pull
requests and pushes to main. The [deployment workflow][deploy] calls the
same checks before manual operations and scheduled drift detection.

The [Google trust condition][trust] pins the repository and owner IDs,
workflow path and main branch. The schedule stays in that workflow.
Its [reusable drift job][drift] only uses the plan identity. Each cloud job
exchanges GitHub OIDC credentials for its own Google identity.

| GitHub environment | Responsibility |
| --- | --- |
| `terraform-plan` | Preview infrastructure and check for drift |
| `terraform-apply` | Apply a reviewed change after approval |
| `kubernetes-deployer` | Bootstrap Argo CD and sync the selected commit |

## Cluster applications

Helm manages Argo CD. The [root Application](../platform/argocd/root.yaml)
uses the [App of Apps pattern][apps] to create six children.
All Git sources pin the dispatched commit. Upstream charts pin a version.
The [projects](../platform/argocd/projects.yaml) restrict repositories,
resource kinds and destinations.

| Application | Source | Role |
| --- | --- | --- |
| `kyverno` | [Kyverno values][kyverno] | Admission and reports |
| `policies` | [Policies](../policies/) | Audit workloads |
| `monitoring` | [Stack][prom] and [dashboards](../dashboards/) | Prometheus and Grafana |
| `observability` | [Alerts](../observability/alerts/) | Evaluate metrics |
| `hubble-ui` | [Hubble UI](../platform/hubble-ui/ui.yaml) | Flow visualization |
| `sample` | [Sample](../sample/) | Exercise the rollout and audit checks |

The [sync script](../scripts/sync_apps.py) installs the projects and root
using a temporary kubeconfig. The CLI uses `--core` and the server stays
internal. The [deployment phases](deployment.md#installation-order)
run sequentially. After the root sync, the workflow waits for Kyverno
before applying audit policies. It selectively syncs only the sample
NetworkPolicies before connectivity. The sample remains a single Argo CD
application throughout.

Monitoring creates the Grafana admin Secret only when missing and waits
for the operator, exporter, Grafana and Prometheus. Platform alerts load
first. The sample SLOs join them after the sample is healthy. Server-side
dry runs precede manifest syncs. The final checks require all six
children and the root to be healthy and synced.
Automatic sync, self-healing and pruning are disabled. Automatic sync
would apply children as soon as the root creates them, bypassing the
Kyverno CRD wait, the Grafana Secret and the dry runs. The `ArgoOutOfSync`
alert reports manual changes instead.

## Runtime details

Kyverno uses three admission replicas. Each requests `40m` CPU so the
replicas can share the three `e2-standard-2` workers with the Dataplane V2
agents. This request does not cap CPU usage. Check scheduling and webhook
latency before increasing load.

Webhook Pods use port `10250` for
[GKE control plane access][firewall]. CI verifies that all six admission
and cleanup controller probes target the named HTTPS port.

Prometheus selects rules labelled `release: monitoring` in `default` and
scrapes kube-state-metrics in `monitoring`. The ServiceMonitor preserves
workload namespace labels. The exporter also watches Argo CD Applications
and Kyverno PolicyReports. Prometheus scrapes kubelet usage and the sample.
Grafana mounts a ConfigMap from the dashboard chart at the same Git
revision. Helm resolves the JSON import placeholders to the provisioned
Prometheus data source. Grafana needs no Kubernetes API access.
Alertmanager reads a separately managed email configuration. See the
[operations guide](runbooks/operations.md) for retention and setup.

[deploy]: ../.github/workflows/kubernetes-deployment.yml
[drift]: ../.github/workflows/drift-detection.yml
[trust]: ../infrastructure/bootstrap/workload-identity.tf
[apps]: https://argo-cd.readthedocs.io/en/stable/operator-manual/cluster-bootstrapping/
[kyverno]: ../platform/kyverno/values.yaml
[prom]: ../platform/prometheus/values.yaml
[firewall]: https://docs.cloud.google.com/kubernetes-engine/docs/concepts/firewall-rules
