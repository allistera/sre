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

1. Review the [cluster requirements and costs](kubernetes-cluster/README.md).
   The workflow uses the default node pool settings.
2. Review the [bootstrap projects](kubernetes-deployments/argocd/projects.yaml).
   Treat write access to application definitions as cluster administration.
   Empty policy files allow a platform-only deployment with no enforcement.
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
| `GCP_POLICY_SERVICE_ACCOUNT` | Platform bootstrap service account email |

Grant the provisioner access to the state bucket and the permissions in
the cluster guide. The existing `GCP_POLICY_SERVICE_ACCOUNT` now needs
bootstrap privileges. Review these before granting access. It must connect
to GKE, check readiness, watch nodes, install the Argo CD chart including
namespaces, CRDs and cluster RBAC, manage projects and Applications, read
Kyverno readiness and dry-run policies. The Argo CD CLI uses `--core` with
a temporary kubeconfig and needs access to Argo CD resources, Secrets and Pod
port forwarding. The Argo CD server stays internal. No Argo CD token is needed.

Terraform keeps state under `gke/<project-id>/<cluster-name>` in the bucket.
Reuse the same bucket and prefix for retries. Plans containing deletions or
replacements stop before apply.

## Application rollout

The [sync script](.github/scripts/sync_apps.py) applies the projects and
root, syncs the root and then Kyverno, and waits for the validation CRDs and
admission deployment. Kyverno uses three admission replicas. Its webhook
Pods listen on port 10250 for [GKE control-plane access](https://docs.cloud.google.com/kubernetes-engine/docs/concepts/firewall-rules).
Admission excludes `kube-system`, `argocd` and `kyverno`.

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
and Terraform. CI lints the three Helm charts, checks rendered resources
against Kubernetes and Argo CD schemas and runs Kyverno CLI tests when
`kyverno-test.yaml` cases exist. The Python tests mock external commands and
the Terraform tests mock Google Cloud. These checks do not verify live admission.

Run the lint checks from the repository root with Bash, Go, pipx,
Helm 4.3.3, kubeconform 0.8.0, Terraform 1.17.3 and TFLint 0.66.0.

```bash
shopt -s nullglob
go run github.com/rhysd/actionlint/cmd/actionlint@v1.7.12 .github/workflows/*.{yml,yaml}
pipx run --spec yamllint==1.38.0 yamllint --strict .github/workflows kubernetes-deployments kubernetes-policies tests/kubernetes-policies
pipx run .github/scripts/validate_apps.py
cd kubernetes-cluster
terraform fmt -check -diff -recursive
terraform fmt -check -diff - < terraform.tfvars.example
terraform fmt -check -diff - < backend.tf.example
terraform init -backend=false -input=false -lockfile=readonly
terraform validate
tflint --init
tflint --recursive
```
