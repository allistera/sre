# Deployment and teardown

## Before the first deployment

Complete the [Google Cloud bootstrap](../infrastructure/bootstrap/README.md)
once in a dedicated project. The [configuration helper][helper] checks the
three GitHub environments and sets nine [repository variables][outputs].
Review [requirements and costs](../infrastructure/gke/README.md).
The default pool runs one `e2-medium` worker per zone, typically three in
total. Idle workers still incur charges. Check [budget settings][costs]
before previewing a plan.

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
   retires the previous sample if installed before syncing the
   [applications](architecture.md#cluster-applications).
   Inspect the [deployment report](runbooks/operations.md) and any
   diagnostic counts before relying on the environment.

Use the [connection instructions][connect] to inspect the deployed revision,
[policy reports](policies.md) and [alert status](runbooks/replicas.md).
For a partial rollout, follow the [recovery runbook](runbooks/rollout.md).

## Retire the sample on existing clusters

The next approved `apply` runs [targeted cleanup](../scripts/retire_sample.py)
before the root sync. It checks the old project, repository, destination
and Argo CD tracking IDs. It deletes only the sample Application, SLO
rule, ServiceMonitor, Deployment, Service, disruption budget, two network
policies, server ConfigMap and finally the sample AppProject. Each delete
requires the original object UID. Automatic pruning stays off.

Missing resources are skipped. Without the old project the step does
nothing. If ownership checks fail, inspect the conflicting object and
resolve the mismatch before retrying. After sync, verify the four child
applications and three dashboards. The default namespace may be empty.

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
   removal of deletion protection. The worker type and dataplane stay
   unchanged. If you stop here, restore protection with `apply` only when
   the plan changes nothing else. For legacy clusters, use the previous
   matching configuration to restore protection.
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
