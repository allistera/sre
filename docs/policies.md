# Policy catalogue

All 16 Kyverno ValidatingPolicies audit creates and updates in `default`.
They use `Audit` with `failurePolicy: Ignore`. Violations do not block
admission. Background scans also check existing workloads. Check controller
health before interpreting an empty report.

## Resources and images

These checks apply to each regular and init container in Pods. Kyverno
also generates rules for Pod controllers.

| [Resources](../policies/resources/) | Remediation |
| --- | --- |
| `require-cpu-requests` | Set a positive CPU request for scheduling. |
| `require-memory-requests` | Reserve memory for the working set. |
| `require-resource-limits` | Set positive CPU and memory limits. |

Kubernetes can copy limits into omitted requests before admission. CI
checks the original limits-only manifest, so live reports can differ.

| [Supply chain](../policies/supply-chain/) | Remediation |
| --- | --- |
| `disallow-latest` | Avoid explicit and implicit latest tags. |
| `require-image-digest` | Pin the exact image with a SHA-256 digest. |

Digest checks validate the reference format. They do not verify signatures
or establish trust in the publisher.

## Reliability

[These checks](../policies/reliability/) cover Deployments and StatefulSets.
The three probe rules also cover DaemonSets.

| Policy | Remediation |
| --- | --- |
| `require-liveness-probe` | Detect stuck application containers. |
| `require-readiness-probe` | Keep unready containers out of service. |
| `validate-probe-timeouts` | Use 1 second to one period for each probe. |
| `require-minimum-replicas` | Set at least two replicas for redundancy. |
| `require-pdb` | Select the Pods with a PodDisruptionBudget. |
| `require-topology-spread` | Add a spread constraint selecting these Pods. |

Timeout checks include startup probes. The disruption budget check requires
list access to PodDisruptionBudgets. Review the budget thresholds separately.

## Security, networking and governance

[Security](../policies/security/) checks regular and init containers.

- `require-non-root` checks effective `runAsNonRoot`. Set it on the Pod or
  each container and remove conflicting overrides.
- `disallow-privilege-escalation` requires `allowPrivilegeEscalation: false`
  on each container.

[Networking](../policies/networking/) checks traffic controls and exposure.

- `require-network-policy` looks for a NetworkPolicy selecting the Pod
  template of a Deployment or StatefulSet. Kyverno needs list access.
  Review the actual traffic rules and the cluster's enforcement capabilities.
  A selector match alone does not prove isolation.
- `restrict-service-exposure` flags NodePort, LoadBalancer and external
  IPs. Prefer ClusterIP for internal Services. Review intentional exposure,
  including internal load balancers, before changing a Service.

[Governance](../policies/governance/) uses `require-workload-labels` to
check Deployment and StatefulSet metadata. Set `app.kubernetes.io/name`,
`owner` and `environment` to non-empty values so responders can identify
the application, team and environment.

## Inspect reports

With [cluster access][connect], inspect policy readiness and findings.

```sh
kubectl get validatingpolicies.policies.kyverno.io
kubectl -n default get policyreports
kubectl -n default describe policyreports
```

Compare [compliant and non-compliant examples](../tests/policies/) against
live reports before expanding scope or enabling enforcement. Follow the
[contribution guide](../CONTRIBUTING.md) to add a rule.

[connect]: ../infrastructure/gke/README.md#connect-and-inspect-applications-locally
