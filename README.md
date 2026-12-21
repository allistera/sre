# GKE Standard with Argo CD, Kyverno and Prometheus

[![Checks on main](https://github.com/allistera/sre/actions/workflows/kubernetes-deployment.yml/badge.svg?branch=main&event=push)](https://github.com/allistera/sre/actions/workflows/kubernetes-deployment.yml?query=branch%3Amain+event%3Apush)

Terraform provisions a regional Google Kubernetes Engine (GKE) Standard
cluster. Argo CD deploys Kyverno, Prometheus Operator and the workload
policies and alerts. Pull requests and pushes to `main` run checks only.

[Deploy](#deploy-from-github-actions) · [Add policies](#add-policies) ·
[Run checks](#checks) · [Tear down](#drift-and-teardown)

> [!NOTE]
> The [readiness policies](#readiness-policies) audit workloads in the
> `default` namespace. Violations appear in reports and do not block admission.

## Repository layout

| Directory | Contents |
| --- | --- |
| [google-cloud-bootstrap/](google-cloud-bootstrap/) | Google Cloud APIs, IAM, GitHub federation and state storage |
| [kubernetes-cluster/](kubernetes-cluster/) | GKE cluster, private workers, VPC and Cloud NAT |
| [kubernetes-deployments/](kubernetes-deployments/) | Argo CD projects, applications and Helm values |
| [kubernetes-policies/](kubernetes-policies/) | Resource, reliability and supply chain policies, plus alerts |
| [tests/kubernetes-policies/](tests/kubernetes-policies/) | Compliant and non-compliant test fixtures |

## Deploy from GitHub Actions

Complete the [Google Cloud bootstrap](google-cloud-bootstrap/README.md) once.
Review [requirements and costs](kubernetes-cluster/README.md#requirements-and-costs).
The default pool runs one `e2-medium` worker per zone, typically three in
total. Idle workers still incur charges.

As `allistera`, open [Kubernetes plan, apply and destroy](https://github.com/allistera/sre/actions/workflows/kubernetes-deployment.yml)
and select **Run workflow** on `main`.

1. Choose `plan` (the default) for a read-only preview.
2. Start a new run with `apply`. Read its **Review cluster plan** summary
   for resource actions and changed field names. Check the code for values.
3. Approve **Apply approved cluster plan** (`terraform-apply`). This is the
   only approval. Terraform regenerates the plan and rejects mismatches,
   deletions and replacements.
4. Check that **Bootstrap Argo CD and sync applications** succeeds. This job
   starts automatically. You can also [inspect the applications locally](kubernetes-cluster/README.md#connect-and-inspect-applications-locally).

<details>
<summary>Workflow identities and plan verification</summary>

Each cloud job uses a separate GitHub environment and Google identity.
The [bootstrap helper](google-cloud-bootstrap/configure-github.sh) sets
the nine [repository variables](google-cloud-bootstrap/outputs.tf).

The [plan check](.github/scripts/cluster_plan.py) compares the operation,
state bucket, Terraform version, variables, resource changes and output
changes with the reviewed plan. Binary plans and state stay out of GitHub.

</details>

## Application rollout

The [workflow](.github/workflows/kubernetes-deployment.yml) waits for the API
and primary nodes, then installs or upgrades Argo CD with Helm. The
[sync script](.github/scripts/sync_apps.py) uses a temporary kubeconfig and
`argocd --core` to keep the server internal. Every Git source points to the
selected commit.

Argo CD syncs the [App of Apps](https://argo-cd.readthedocs.io/en/stable/operator-manual/cluster-bootstrapping/)
in dependency order.

1. [sre](kubernetes-deployments/applications/) creates or updates the child
   applications in `argocd`.
2. [kyverno](kubernetes-deployments/applications/templates/kyverno.yaml)
   installs the pinned chart. The workflow waits for the validation CRDs and
   admission controller.
3. [monitoring](kubernetes-deployments/applications/templates/monitoring.yaml)
   installs Prometheus Operator, Prometheus and kube-state-metrics. The
   workflow waits for their CRDs, deployments and Prometheus availability.
4. [policies](kubernetes-deployments/applications/templates/policies.yaml)
   syncs the policies and alerts after a server-side dry run.

**If a sync fails**, the cluster may be partially deployed and still billable.
Revert the change on `main` and run `apply` again. Automatic sync, self-healing
and pruning are off. Remove obsolete resources separately, even after
deleting their files.

### Readiness policies

| Scope | Checks |
| --- | --- |
| [Pod resources](kubernetes-policies/resources/) | Positive CPU and memory requests and limits for each container and init container |
| [Container images](kubernetes-policies/supply-chain/) | A SHA-256 digest and no explicit or implicit `latest` tag |
| [Deployments and StatefulSets](kubernetes-policies/reliability/) | At least two replicas, a matching PodDisruptionBudget and a topology spread constraint that selects the Pods |
| Deployments, StatefulSets and DaemonSets | Liveness and readiness probes on each application container. Each configured probe, including startup, must time out within its period. |

Kyverno also checks Pod templates through controller rule generation.
Kubernetes can copy limits into missing requests before admission. CI tests
the original limits-only manifest, so live results can differ. The budget
check needs permission to list PodDisruptionBudgets in the workload namespace.

After deployment, inspect `kubectl get validatingpolicies.policies.kyverno.io`
and `kubectl get policyreports -n default`. Verify reports with representative
workloads before broadening the namespace selector or enabling enforcement.

### Replica availability alerts

Every `apply` deploys the [readiness alerts](kubernetes-policies/monitoring/production-readiness-alerts.yaml).
Prometheus selects rules labelled `release: monitoring` in `default`. The
alerts fire when a Deployment has too few available replicas or a StatefulSet
has too few ready replicas for ten minutes.

The [monitoring stack](kubernetes-deployments/monitoring/values.yaml) collects
Deployment and StatefulSet metrics from `default`. Prometheus runs internally
with 24 hours of ephemeral retention. Alerts appear in Prometheus. No external
notifications are configured.

With [cluster access](kubernetes-cluster/README.md#connect-and-inspect-applications-locally),
run the following commands and open [Alerts](http://localhost:9090/alerts)
to check that both rules are loaded.

```sh
kubectl -n default get prometheusrule production-readiness-alerts
kubectl -n monitoring port-forward service/monitoring-prometheus 9090:9090
```

### Add policies

1. Add a `.yaml` file under [kubernetes-policies/](kubernetes-policies/).
   Start in audit mode and scope rules to application namespaces. Kyverno
   admission excludes `kube-system`, `argocd` and `kyverno`.
2. Check [project permissions](kubernetes-deployments/argocd/projects.yaml).
   Allowed resources include Kyverno validation rules, native admission
   policies and bindings, and `PrometheusRule`. Namespaced resources target
   `default`. Update the project and dry run for other kinds or namespaces.
   Install any additional controllers and CRDs before adding their resources.
3. Add `kyverno-test.yaml` and fixtures under
   [tests/kubernetes-policies/](tests/kubernetes-policies/). Verify live
   admission before expanding enforcement.

<details>
<summary>Controller configuration and upgrades</summary>

[Kyverno](kubernetes-deployments/kyverno/values.yaml) runs three admission
replicas. Webhook Pods listen on port `10250` for
[GKE control plane access](https://docs.cloud.google.com/kubernetes-engine/docs/concepts/firewall-rules).
CI checks that the startup, liveness and readiness probes for the admission
and cleanup controllers target their named `https` port.

To add a controller, create an [Application template](kubernetes-deployments/applications/templates/),
pin its chart and use the same Git revision for its values as Kyverno.
Review the project sources, destination and RBAC. Extend
[chart validation](.github/scripts/validate_apps.py) and add the sync step
to [sync_apps.py](.github/scripts/sync_apps.py) in dependency order.

Keep Argo CD itself under Helm management. Update its
[chart version](kubernetes-deployments/argocd/chart-version) and the
[matching CLI checksum](.github/scripts/install_tools.sh) together.

</details>

## Checks

CI checks workflow syntax, YAML, shell scripts, both Terraform roots and
four Helm charts. It validates Kubernetes, Argo CD and Prometheus schemas,
checks rule and scrape selectors and runs `promtool check rules`.
Python and Terraform tests use mocks. Kyverno tests run
when `kyverno-test.yaml` fixtures exist. CI does not test live admission.

<details>
<summary>Run lint and validation locally</summary>

Run from the repository root in Bash with Go, pipx, Helm 4.3.3,
kubeconform 0.8.0, promtool 3.17.0, Terraform 1.17.3 and TFLint 0.66.0.

```bash
shopt -s nullglob
go run github.com/rhysd/actionlint/cmd/actionlint@v1.7.12 \
  .github/workflows/*.{yml,yaml}
pipx run --spec yamllint==1.38.0 yamllint --strict \
  .github/workflows .github/dependabot.yml kubernetes-deployments \
  kubernetes-policies tests/kubernetes-policies
bash -n google-cloud-bootstrap/configure-github.sh
bash -n .github/scripts/install_tools.sh
pipx run .github/scripts/validate_apps.py

for root in google-cloud-bootstrap kubernetes-cluster; do
  (
    cd "$root" || exit 1
    terraform fmt -check -diff -recursive
    terraform fmt -check -diff - < terraform.tfvars.example
    if [[ "$root" == kubernetes-cluster ]]; then
      terraform fmt -check -diff - < backend.tf.example
    fi
    terraform init -backend=false -input=false -lockfile=readonly
    terraform validate
    tflint --init
    tflint --recursive
  )
done
```

</details>

[Dependabot](.github/dependabot.yml) checks for non-major GitHub Actions
and Terraform updates weekly.

## Drift and teardown

With `GCP_PROJECT_ID` set, a read-only plan runs daily at 05:17 UTC.
It skips empty state and fails for review if it detects drift.

### Preview and destroy the cluster

> [!WARNING]
> Destroying the cluster removes workloads, the node pool, NAT, router,
> subnet and VPC. Back up data and remove workloads and cloud-backed
> Services before unlocking. The state bucket, IAM and APIs remain.

Run each operation separately on `main` in
[GitHub Actions](https://github.com/allistera/sre/actions/workflows/kubernetes-deployment.yml).
Replace `PROJECT/CLUSTER` with the exact project ID and cluster name.

| Operation | Confirmation | What to review |
| --- | --- | --- |
| `plan-destroy` | Leave blank | Preview deletions and protection status without changing anything. |
| `unlock` | `unlock PROJECT/CLUSTER` | Approve only the removal of deletion protection. The worker type stays as recorded in state. |
| `destroy` | `destroy PROJECT/CLUSTER` | Wait for unlock to succeed, then review the deletion list before approving. |

The workflow verifies resource identities before deletion and checks for
empty cluster state afterwards. Unmanaged resources can still incur charges.
If deletion fails, run `plan-destroy` against the same state before retrying.
If you stop after unlocking, run `apply` to restore deletion protection.
