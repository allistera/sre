# Deployment and teardown

## Before the first deployment

Complete the [Google Cloud bootstrap](../infrastructure/bootstrap/README.md)
once in a dedicated project. The [configuration helper][helper] checks the
three GitHub environments and sets nine [repository variables][outputs].
Review [requirements and costs](../infrastructure/gke/README.md).
The default pool runs one `e2-standard-2` worker per zone, typically three in
total. Idle workers still incur charges. Check [budget settings][costs]
and the [regional version list](../infrastructure/gke/README.md#kubernetes-version)
before previewing a plan. An existing cluster will roll its workers when
it changes machine type. Allow for temporary surge capacity and loss of
ephemeral monitoring history. Review the [bootstrap APIs][apis] when
upgrading an existing project. The cluster job cannot enable project APIs.

[apis]: ../infrastructure/bootstrap/README.md

[costs]: runbooks/operations.md#control-spend

For an existing checkout, keep ignored local files with their Terraform
root. Git does not move untracked files on pull. Back up state securely,
verify the bootstrap state and variables in `infrastructure/bootstrap` and
check the backend and variables in `infrastructure/gke` before planning.
Reinitialise providers and regenerate plans. Keep the existing state bucket,
prefix and workspace. A directory rename requires no resource imports.

## Deploy from GitHub Actions

As `allistera`, open [Kubernetes plan, apply and destroy][workflow] and
select **Run workflow** on `main`.

1. Choose `plan` for a read-only preview. If a legacy cluster shows
   replacement, stop and review the [Dataplane V2 migration guidance][dpv2].
2. Start a new run with `apply`. Inspect **Review cluster plan** for
   resource actions and changed field names. Inspect the code for values.
3. Approve **Apply approved cluster plan** in `terraform-apply`. This is
   the only approval. The [plan check](../scripts/cluster_plan.py)
   regenerates the plan and compares the operation, bucket, Terraform
   version, variables, resource changes and outputs. It refuses mismatches,
   deletions and replacements. Plans and state stay out of GitHub.
4. **Bootstrap Argo CD and sync applications** starts automatically. It
   waits for the API and primary nodes, installs or upgrades Argo CD and
   syncs the [applications](architecture.md#cluster-applications).
   Inspect the [deployment report](runbooks/operations.md) and any
   diagnostic counts before relying on the environment.

Use the [connection instructions][connect] to inspect the deployed revision,
[policy reports](policies.md) and [alert status](runbooks/replicas.md).
For a partial rollout, follow the [recovery runbook](runbooks/rollout.md).

## Installation order

1. **Foundation** Bootstrap IAM and APIs. Terraform provisions networking,
   regional GKE and Dataplane V2. Wait for the API, workers and networking
   agent.
2. **Automation** Install Argo CD. Sync the GitOps root and pin the children
   to the reviewed commit.
3. **Security** Check the Secret Manager CSI driver. Start Kyverno, sync
   admission policies in audit mode and apply the sample NetworkPolicies.
4. **Connectivity** Check GKE Gateway API and an accepted GatewayClass.
   Install ExternalDNS in dry-run mode. Certificate Manager is enabled by
   bootstrap.
5. **Observability** Verify Managed Prometheus and OpenTelemetry collectors.
   Wait for GKE's Hubble relay and deploy the [private UI](runbooks/operations.md#inspect-network-flows).
   Deploy in-cluster Prometheus, Grafana, Alertmanager and platform alerts.
   Install [Headlamp](runbooks/operations.md#open-headlamp) with Helm and
   wait for the dashboard to become ready.
6. **Reliability** Sync the sample, HPA, disruption budget and synthetic
   probe. Load SLOs and verify the service and metrics.
7. **Advanced capabilities** Optional. Linkerd, KEDA and Argo Rollouts stay
   off. Phase 3 already supplies Kyverno for the audit rules.

Google provisions managed add-ons with the cluster in phase 1. Later
phases check them before deploying dependent workloads. A failed phase
stops subsequent installations. Diagnostics still run when connected.
No further approval is needed after **Apply approved cluster plan**.

## Drift and teardown

With `GCP_PROJECT_ID` configured, a read-only plan runs daily at 05:17 UTC.
It skips empty state and fails for review if it detects drift. Review the
summary and run a fresh manual plan before deciding whether to apply.

> [!WARNING]
> Destroying the cluster removes workloads, the node pool, NAT, router,
> subnet and VPC. Back up data and remove workloads and cloud-backed
> Services before unlocking. The state bucket, IAM and APIs remain.

Run each operation separately on `main`. Replace `PROJECT/CLUSTER` with the
exact project ID and cluster name in the **confirmation** input.

1. Select `plan-destroy` and leave confirmation blank. Review the
   deletions and protection status. This preview makes no changes.
2. Choose `unlock` and enter `unlock PROJECT/CLUSTER`. Approve only
   removal of deletion protection. The worker type, Kubernetes versions
   and dataplane stay unchanged. If you stop here, restore protection
   with `apply` only when the plan changes nothing else. For legacy
   clusters, use the previous matching configuration to restore protection.
3. After unlock succeeds, choose `destroy` and enter
   `destroy PROJECT/CLUSTER`. Review the deletion list before approving.

The workflow verifies resource identities and checks for empty cluster
state afterwards. Unmanaged resources can still incur charges. If deletion
fails, preview again against the same state before retrying.

[dpv2]: ../infrastructure/gke/README.md#dataplane-v2
[helper]: ../infrastructure/bootstrap/configure-github.sh
[outputs]: ../infrastructure/bootstrap/outputs.tf
[workflow]: https://github.com/allistera/sre/actions/workflows/kubernetes-deployment.yml
[connect]: ../infrastructure/gke/README.md#connect-and-inspect-applications-locally
