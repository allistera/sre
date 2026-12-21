# Operate the SRE platform

## Read the deployment report

The [workflow](../../.github/workflows/kubernetes-deployment.yml) checks all
workers, Argo CD health and sync, the four Kyverno controllers, audit
policies, policy reports, metrics, the Grafana scrape target and rule
health.
Failure summaries contain counts and known waiting reasons. Inspect the
[rollout runbook](rollout.md) privately for more detail.

The audit check creates two uniquely named, paused Deployments in
`default` with a matching disruption budget and network policy. No Pods
start. The check compares report UIDs for two and zero requested replicas
and checks the compliant workload's readiness metric in Prometheus.
It removes the probes on completion or failure. If a runner was cancelled,
inspect remaining `audit-check-` objects and verify ownership before
removing them. No automatic rollback runs.

## Review readiness

Run `make scorecard` or read the CI summary. Kyverno evaluates the YAML
under [compliant fixtures](../../tests/policies/compliant/) using the
[policy context](../../tests/policies/cluster-resources.yaml). Each
Deployment and StatefulSet receives up to 100 points. Matched rules have
equal weight within each category.

| Category | Points |
| --- | ---: |
| Reliability | 30 |
| Resources | 20 |
| Security | 20 |
| Supply chain | 10 |
| Networking | 10 |
| Governance | 10 |

The default minimum is 85. Set repository variable `READINESS_MINIMUM`
to an integer from 0 to 100. The comma-separated `CRITICAL_POLICIES`
defaults to `disallow-privileged,require-non-root,restrict-host-namespaces`.
Critical findings, failed supporting resources and incomplete evaluations
fail CI. Each violation links to its rule and gives remediation.
The image signature check needs registry access and runs only in Kyverno.
See the [catalogue](../policies.md) for its scope.

CI runs on PRs and again before cloud operations. Require the platform
job in the branch ruleset to make it mandatory for merges. Live score
history in Grafana uses reported pass, fail and error results. Kubernetes
defaults, delayed scans and missing reports can change these scores.
Compare the full policy list with the report before treating it as complete.

## Inspect metrics and dashboards

After an approved deployment, [connect to the cluster][connect]. Grafana
uses an internal Service. Keep this command running in a terminal.

```sh
kubectl -n monitoring port-forward svc/monitoring-grafana 3000:80
```

Open [Grafana](http://localhost:3000) and sign in as `admin`. The workflow
creates the `sre-grafana-admin` Secret once per cluster. On macOS, copy
the password to the clipboard from another terminal without printing it.

```sh
kubectl -n monitoring get secret sre-grafana-admin \
  -o jsonpath='{.data.admin-password}' | base64 -d | pbcopy
```

Clear the clipboard after signing in with `pbcopy </dev/null`. Open
**Dashboards** and select **SRE**. The [three dashboards](../../dashboards/)
already use the in-cluster Prometheus service. Grafana uses ephemeral
storage. Keep dashboard changes in Git because replacing the Pod resets
local edits and accounts to the provisioned configuration.

[connect]: ../../infrastructure/gke/README.md#connect-and-inspect-applications-locally

To inspect Prometheus directly, forward its service separately.

```sh
kubectl -n monitoring port-forward svc/monitoring-prometheus 9090:9090
```

- **Cluster** shows worker readiness, pressure, Argo CD and scrapes.
- **Compliance** groups scores by owner and application, shows violations
  and compares with the previous day.
- **Costs** shows observed worker hours, illustrative worker spend and
  demand relative to CPU and memory requests. Match the example rate to
  your own before using it for planning.

Workload scores and request utilisation can be empty when no workloads
run in `default`. Worker history covers up to 30 days. Prometheus uses
ephemeral storage with 32-day and 4 GB retention limits. Replacing a Pod
can reset history.

## Respond to alerts

| Signal | First action |
| --- | --- |
| Crash loop, restarts or OOM | Check exit reason, limits and previous logs. |
| Unschedulable Pod or node pressure | Check events, requests and capacity. |
| Failed Job | Inspect completion status and retry limits before rerunning. |
| Argo CD health or sync | Compare the selected revision with live state. |
| Policy violation | Inspect the report and follow the policy message. |
| Failed scrape or missing data | Check targets, discovery, RBAC and rules. |
| Allocation warning | Review usage and manual teardown. |

After remediation confirm metrics return and the alert resolves. For
replica alerts see the [replica runbook](replicas.md).

## Configure email privately

Prometheus routes to Alertmanager. Without the `sre-email` Secret in
`monitoring` the operator uses a no-op receiver. Provision the key
`alertmanager.yaml` externally with a complete Alertmanager configuration.
The following example uses reserved example addresses. Replace the SMTP
host, sender and recipient privately. Add any required SMTP authentication
in the secret manager. Never put credentials or real destinations in Git.

```yaml
global:
  smtp_smarthost: smtp.example.org:587
  smtp_from: sre@example.org
  smtp_require_tls: true
route:
  receiver: email
  group_by: [alertname, namespace]
  group_wait: 30s
  group_interval: 5m
  repeat_interval: 4h
receivers:
  - name: email
    email_configs:
      - to: oncall@example.org
        send_resolved: true
```

Validate the private configuration with `amtool check-config`. Check
Alertmanager readiness and notification failures after provisioning.
Confirm delivery with an authorised test before relying on email.
Recreate the Secret after cluster teardown.

## Control spend

The plan defaults to a **£100 monthly budget**. The example model uses
730 hours, £0.03 per worker hour and £0.06 per hour for shared costs.
These are illustrative inputs. Three workers produce £109.50 per month.
Use these optional repository variables to supply your own assumptions.

| Variable | Meaning |
| --- | --- |
| `MONTHLY_BUDGET_GBP` | Warning threshold in pounds |
| `WORKER_GBP_HOUR` | Hourly rate per planned worker, including disk |
| `PLATFORM_GBP_HOUR` | Combined hourly cluster and networking overhead |
| `REMIND_AFTER_HOURS` | Daily reminder threshold, default 24 hours |

Estimates use planned zones or assume three when unknown. Review usage,
credits, tax and actual billing separately. Warnings do not cap spending.
The daily drift job also checks age and flags matching VPC, router and
NAT resources if the cluster is absent, even with empty Terraform state.
Inspect the project before acting on a name match. Unrelated resources,
disks and load balancers are outside this scan.

Review peaks below 25% of requests or sustained use above 90% alongside
throttling and OOM history. Verify changes under realistic load. Resizing and
[teardown](../deployment.md#drift-and-teardown) remain manual.
