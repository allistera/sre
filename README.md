# GKE Standard with Argo CD and Kyverno

The [manual workflow](.github/workflows/kubernetes-deployment.yml) provisions
GKE Standard with Terraform, waits for the API and primary nodes, then installs
or upgrades Argo CD with Helm. The `sre` root Application manages two children
using [App of Apps](https://argo-cd.readthedocs.io/en/stable/operator-manual/cluster-bootstrapping/).

| Application | Source | Responsibility |
| --- | --- | --- |
| `sre` | [Local Helm chart](kubernetes-deployments/applications/) | Creates and updates the child Applications in `argocd` |
| `kyverno` | [Pinned chart and Git values](kubernetes-deployments/applications/templates/kyverno.yaml) | Installs the policy controllers and CRDs in the cluster |
| `policies` | [Policy directory](kubernetes-policies/) | Syncs nested `.yaml` files after Kyverno is healthy |

The workflow pins all Git sources to the dispatched commit. Pull requests and
pushes to `main` only run checks. Automatic sync, self-healing and pruning are
off. Removing a file leaves existing resources in the cluster. Review and
remove obsolete resources separately. A failed sync can leave a partial
deployment and a billable cluster. Revert the change on `main` and dispatch
again to restore previous definitions.

## Deploy from GitHub Actions

1. Complete the [Google Cloud bootstrap](google-cloud-bootstrap/README.md) once.
   Review [costs](kubernetes-cluster/README.md) and the
   [Argo CD projects](kubernetes-deployments/argocd/projects.yaml).
2. In **Actions → Kubernetes plan, apply and destroy**, run the workflow on
   `main` as `allistera`. The default `plan` operation checks the proposed
   infrastructure changes without applying them.
3. Choose `apply` for a rollout. Read the **Review cluster plan** summary
   before approving **Apply approved cluster plan** (`terraform-apply`).
   This is the only approval. Logs show resource actions and
   changed field names. Inspect the corresponding code for values. The
   approved job creates a fresh plan and refuses to apply if its inputs,
   resource changes, outputs or backend bucket differ. No binary plan or
   state is uploaded to GitHub. `apply` blocks deletes and replacements.
4. After Terraform succeeds, **Bootstrap Argo CD and sync applications**
   runs automatically. It checks the API and worker nodes, installs or
   upgrades Argo CD and syncs the applications. The CLI uses
   `--core` with a temporary kubeconfig. The server stays internal.

Each cloud job uses a separate protected GitHub Environment and Google
identity. The [configuration helper](google-cloud-bootstrap/configure-github.sh)
populates these repository variables from Terraform outputs.

| Variable | Value |
| --- | --- |
| `GCP_PROJECT_ID` | Target Google Cloud project ID |
| `GKE_REGION` | Regional location, such as `europe-west2` |
| `GKE_CLUSTER_NAME` | Cluster name, such as `sre-cluster` |
| `TF_STATE_BUCKET` | Existing private GCS bucket name without `gs://` |
| `GCP_WORKLOAD_IDENTITY_PROVIDER` | Full Workload Identity Federation provider resource name |
| `GCP_PLAN_SERVICE_ACCOUNT` | Read-only infrastructure planning identity |
| `GCP_TERRAFORM_SERVICE_ACCOUNT` | Approved apply and teardown identity |
| `GKE_NODE_SERVICE_ACCOUNT` | Bootstrapped GKE worker identity |
| `GCP_POLICY_SERVICE_ACCOUNT` | Platform bootstrap service account email |

## Drift and teardown

The workflow checks for planned changes daily at 05:17 UTC once
`GCP_PROJECT_ID` is configured. A non-empty plan fails the scheduled job for
review. It never applies changes. Empty state is skipped before the first
deployment and after teardown.

### Preview and destroy the cluster

In **Actions → Kubernetes plan, apply and destroy**, select `main` and
choose `plan-destroy`. Leave **confirmation** empty. The run lists the
proposed deletions and reports whether the cluster is protected. It cannot
apply changes. The preview works while deletion protection is enabled.

Before deleting anything, back up data and remove workloads and cloud-backed
Services. Run two separate workflow dispatches from `main`. Replace `PROJECT`
and `CLUSTER` with the exact project ID and cluster name.

1. Select `unlock`, enter `unlock PROJECT/CLUSTER` in **confirmation** and
   approve the plan. The workflow uses the worker machine type recorded in
   Terraform state so a new default cannot resize the pool during unlock.
   Only the deletion protection change is allowed.
2. Once `unlock` succeeds, start a new `destroy` run from `main`.
   Enter `destroy PROJECT/CLUSTER` and verify the deletion
   list before approving. This deletes the GKE cluster, workloads, node pool,
   NAT, router, subnet and VPC. The state bucket, IAM and APIs remain.

The workflow checks the identities of resources in the deletion plan, then
checks for empty cluster state after applying. This does not inventory
unmanaged cloud resources. A failed apply may leave billable resources.
Use `plan-destroy` to inspect what remains before retrying `destroy` against
the same state. If you stop after unlocking, run `apply` to restore protection.

## Application rollout

The [sync script](.github/scripts/sync_apps.py) applies the projects and
root, syncs the root and then Kyverno, and waits for the validation CRDs and
admission deployment. Kyverno uses three admission replicas. Its webhook
Pods listen on port 10250 for [GKE control-plane access](https://docs.cloud.google.com/kubernetes-engine/docs/concepts/firewall-rules).
The admission and cleanup controllers use their named `https` port for
startup, liveness and readiness probes. CI checks all six probe targets
against the rendered container ports.
Admission excludes `kube-system`, `argocd` and `kyverno`.

Empty policy files allow platform setup without enforcement.
If any policies are populated, the workflow runs a server-side dry run of
all of them before asking Argo CD to sync. Keep test inputs under
[tests/kubernetes-policies/](tests/kubernetes-policies/). Start with audit
rules scoped to application namespaces. The policies project permits Kyverno
validation rules, native admission policies and bindings, and PrometheusRule.
Namespaced resources target `default`. Other namespaces or kinds need explicit
project and dry-run updates. Install any additional controllers and CRDs
before adding their resources, including the Prometheus Operator for alerts.

To add a controller, add an Application under
`kubernetes-deployments/applications/templates/`, pin its chart, and reference
its values at the same Git revision as Kyverno. Review the project sources,
destination and RBAC, extend chart validation and add a manual sync in
`sync_apps.py` in dependency order. Keep Helm ownership of Argo CD itself.
Update [chart-version](kubernetes-deployments/argocd/chart-version) and the
[matching CLI checksum](.github/scripts/install_tools.sh) together.

## Checks

Pull requests, pushes to `main` and manual runs check workflow syntax, YAML
and both Terraform roots. [Dependabot](.github/dependabot.yml) checks GitHub
Actions and Terraform dependencies weekly for non-major updates. Keep Helm
chart versions and CLI checksums paired during manual updates. CI lints the three Helm charts, checks rendered resources
against Kubernetes and Argo CD schemas and runs Kyverno CLI tests when
`kyverno-test.yaml` cases exist. The Python tests mock external commands and
the Terraform tests mock Google Cloud. These checks do not verify live admission.

Run the lint checks from the repository root with Bash, Go, pipx,
Helm 4.3.3, kubeconform 0.8.0, Terraform 1.17.3 and TFLint 0.66.0.

```bash
shopt -s nullglob
go run github.com/rhysd/actionlint/cmd/actionlint@v1.7.12 .github/workflows/*.{yml,yaml}
pipx run --spec yamllint==1.38.0 yamllint --strict .github/workflows .github/dependabot.yml kubernetes-deployments kubernetes-policies tests/kubernetes-policies
pipx run .github/scripts/validate_apps.py
bash -n google-cloud-bootstrap/configure-github.sh
bash -n .github/scripts/install_tools.sh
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
