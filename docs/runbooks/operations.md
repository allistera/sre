# Operate the SRE demo

## Read the deployment report

The [workflow](../../.github/workflows/kubernetes-deployment.yml) checks all
workers, Argo CD health and sync, the four Kyverno controllers, audit
policies, sample HTTP response, policy reports, metrics, the Grafana
scrape target and rule health.
Failure summaries contain counts and known waiting reasons. Inspect the
[rollout runbook](rollout.md) privately for more detail.

The audit check creates a uniquely named zero-replica Deployment in
`default`. It compares report UIDs for the real sample and the temporary
Deployment, then deletes the temporary object even after a failed check.
If a runner was cancelled, inspect any remaining `audit-check-` Deployment
and verify ownership before removing it. No automatic rollback runs.

The sample is internal. Its readiness probe exercises `/synthetic` every
ten seconds. To exercise a real request, forward the service locally
and visit the root path on port 8080.

```sh
kubectl -n default port-forward svc/sample 8080:8080
```

If probes time out, compare Pod restarts and node pressure with
`sample_disconnects_total`. This counter includes probes and scrapers
that disconnected during a response. Only failed writes on `/` and
`/synthetic` count toward `sample_errors_total`. The server handles
connections concurrently with a five-second socket timeout. Probes have
three seconds to respond. The startup probe waits five seconds for Python
to bind its socket, then allows twelve attempts.

When editing the embedded server, update `checksum/server` in the Pod
template with `shasum -a 256 sample/server.yaml`. This rolls the Pods
without leaving another obsolete ConfigMap for Argo CD to prune.

The HPA targets 70% of requested CPU across two to four replicas. Argo CD
seeds two replicas on creation and respects the HPA count on updates.
The disruption budget keeps one Pod available during voluntary evictions.

Every minute a separate `sample-synthetic` CronJob calls
`http://sample:8080/synthetic` from `default`. It checks DNS, Service
routing, HTTP status and the response body. The deployment report requires
a new success since verification started. `SampleSyntheticStale` warns
when the last success is over three minutes old or missing and this
condition persists for two minutes. Inspect the CronJob, Jobs, network
policies and kube-state-metrics before treating a missing metric as a
service outage.

## Review readiness

Run `make scorecard` or read the CI summary. Kyverno evaluates the YAML
under [sample](../../sample/) using the namespace, budgets and network
policies as local context. Each Deployment and StatefulSet receives up to
100 points. Matched rules have equal weight within each category.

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

## Open Headlamp

The observability phase installs the [official Headlamp chart][headlamp]
in the `headlamp` namespace. [Connect to the cluster][connect] and keep
this terminal open while you use the dashboard.

```sh
kubectl -n headlamp port-forward --address 127.0.0.1 service/headlamp 4466:80
```

Open [Headlamp](http://127.0.0.1:4466). From another terminal on macOS,
copy a short-lived viewer token without printing it.

```sh
kubectl -n headlamp create token headlamp-viewer --duration=1h | pbcopy
```

The viewer can read workloads and logs across namespaces. It cannot read
Secrets, list nodes or modify workloads. For administrative work, sign
out of the viewer session and request a separate 15-minute token.

```sh
kubectl -n headlamp create token headlamp-admin --duration=15m | pbcopy
```

Paste the selected token into the login form and clear the clipboard
with `pbcopy </dev/null`. The `headlamp-admin` account has full
`cluster-admin` access, including Secrets and deletion in all namespaces.
The binding persists after the token expires. Restrict who can request
tokens or deploy workloads in `headlamp`. The dashboard Pod uses a
separate service account with neither binding.

Sign out and stop the port-forward with Ctrl+C when finished.

### Headlamp plugins

The image serves the official Prometheus plugin. An init container
installs the official AI Assistant and Kyverno plugins from pinned
releases. It checks each archive's SHA-256 before unpacking it into a
read-only volume. A mismatch or download failure keeps Headlamp from
starting. Update a plugin's version and checksum together in the
[Headlamp values](../../platform/headlamp/values.yaml).

- **Kyverno** lists policies and reports. Its views use your login's
  permissions.
- **Prometheus** adds charts to workload details. It queries Prometheus
  through the Kubernetes API service proxy. The viewer role cannot use
  service proxies. The GKE control plane may also be unable to reach Pod
  port 9090. In either case the charts stay empty.
- **AI Assistant** is an alpha plugin. Choose a provider and enter its
  API key in Headlamp. The browser stores the key, so it never enters the
  repository or cluster. The plugin sends cluster details from your session
  to that provider. Under `headlamp-admin` it can propose changes with that
  login. Use the viewer token unless you need it to act.

[headlamp]: https://headlamp.dev/docs/latest/installation/in-cluster/

## Inspect network flows

After you [connect to the cluster][connect], forward the Hubble UI to
your machine. Keep this command running while you use the UI.

```sh
kubectl -n gke-managed-dpv2-observability port-forward \
  --address 127.0.0.1 service/hubble-ui 16100:80
```

Open [Hubble UI](http://127.0.0.1:16100) and select `default` to see
the sample service map and live flows. The UI has no login. Keep it on
loopback and stop the forward with Ctrl+C when finished. A NetworkPolicy
blocks ingress from other Pods. The backend uses GKE's relay client
certificate and can list and watch namespaces.

If the map stays empty, check the [relay and recent flows][relay] and
wait for the next sample probe. Restart the UI Deployment after changing
the nginx ConfigMap so nginx reloads its configuration.

[relay]: ../../infrastructure/gke/README.md#inspect-network-flows-with-hubble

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
**Dashboards** and select **SRE**. The [five dashboards](../../dashboards/)
already use the in-cluster Prometheus service. Grafana uses ephemeral
storage. Keep dashboard changes in Git because replacing the Pod resets
local edits and accounts to the provisioned configuration.

[connect]: ../../infrastructure/gke/README.md#connect-and-inspect-applications-locally

To inspect Prometheus directly, forward its service separately.

```sh
kubectl -n monitoring port-forward svc/monitoring-prometheus 9090:9090
```

- **Cluster** shows worker readiness, pressure, Argo CD and scrapes.
- **Application** separates total and non-probe requests and shows restarts.
- **Compliance** groups scores by owner and application, shows violations
  and compares with the previous day.
- **SLOs** shows budget remaining and burn rates. Availability targets
  99.9% of minutes with a successful sample scrape. Success targets 99.5%
  of responses written without an I/O failure. Latency targets 95% of
  responses within 500 ms. The latter two include synthetic requests.
  These are internal indicators. They cannot measure client network time.
- **Costs** shows observed worker hours, illustrative worker spend and
  demand relative to CPU and memory requests. Match the example rate to
  your own before using it for planning.

The rolling period is 30 days. Remaining budget is one minus the observed
bad fraction divided by the allowed bad fraction. Negative means exhausted.
Missing request traffic yields no request ratio. History is partial after
startup or storage loss. The 32-day, 4 GB retention limits use ephemeral
storage. Replacing a Pod can reset history. A persistent volume is not
used because cluster teardown would leave its Persistent Disk behind.

Managed Service for Prometheus keeps node, Pod and container metrics
outside the cluster. Query them in Cloud Monitoring after a reset. It does
not collect the sample, Argo CD or policy series, so the SLO, compliance
and cost dashboards restart from the replacement Pod.

## Respond to alerts

| Signal | First action |
| --- | --- |
| Fast or slow burn | Compare availability, latency and errors with rollouts. |
| Crash loop, restarts or OOM | Check exit reason, limits and previous logs. |
| Unschedulable Pod or node pressure | Check events, requests and capacity. |
| Failed Job | Inspect completion status and retry limits before rerunning. |
| Argo CD health or sync | Compare the selected revision with live state. |
| Policy violation | Inspect the report and follow the policy message. |
| Failed scrape or missing data | Check targets, discovery, RBAC and rules. |
| Idle demo or allocation warning | Review usage and manual teardown. |

Fast burn requires over 14.4 times budget consumption across 5 minutes
and 1 hour for 2 minutes. Slow burn requires over 6 times across 30
minutes and 6 hours for 15 minutes. Verify both windows recover.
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
730 hours, £0.06 per `e2-standard-2` worker hour and £0.06 per hour for
shared costs. These illustrative inputs total £175.20 per month for three
workers. The earlier `e2-medium` example uses £0.03 per worker hour.
Use these optional repository variables to supply your own assumptions.

| Variable | Meaning |
| --- | --- |
| `MONTHLY_BUDGET_GBP` | Warning threshold in pounds |
| `WORKER_GBP_HOUR` | Hourly rate per planned worker, including disk |
| `PLATFORM_GBP_HOUR` | Combined hourly cluster and networking overhead |
| `REMIND_AFTER_HOURS` | Daily reminder threshold, default 24 hours |

Estimates use planned zones or assume three when unknown. Review usage,
credits, tax and actual billing separately. Warnings do not cap spending.
The bootstrap [spend budget](../../infrastructure/bootstrap/README.md#spend-budget)
emails billing contacts about actual and forecast spend.
The daily drift job also checks age and flags matching VPC, router and
NAT resources if the cluster is absent, even with empty Terraform state.
Inspect the project before acting on a name match. Unrelated resources,
disks and load balancers are outside this scan.

The idle alert waits for six hours of no non-probe requests. Review peaks
below 25% of requests or sustained use above 90% alongside throttling and
OOM history. Verify changes under realistic load. Resizing and
[teardown](../deployment.md#drift-and-teardown) remain manual.
