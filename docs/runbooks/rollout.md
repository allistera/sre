# Recover a partial rollout

A failed sync may leave a running cluster and billable resources.
Find the first failed job in the [deployment workflow][workflow] and
record the commit and application name.

## Terraform or cluster readiness

If Terraform rejects a changed plan, inspect the new changes and run a
fresh plan. For lock errors, check active runs and GKE operations before
any recovery. Never clear a lock held by an active operation.

If the API or nodes fail readiness, follow the [connection guide][connect].
Check node capacity, pending Pods, evictions and memory pressure before
retrying a controller installation.

```sh
kubectl get nodes
kubectl get pods -A
kubectl get events -A --sort-by=.metadata.creationTimestamp
```

## Argo CD or controller failure

```sh
kubectl -n argocd get applications.argoproj.io
kubectl -n argocd describe application sre
kubectl -n kyverno get deployments
kubectl -n monitoring get deployments,prometheus
```

- If the root failed, check its Git revision, source path and project
  permissions. All later phases depend on it.
- For `policies`, check Kyverno CRDs, admission controller availability
  and the failing server-side dry run. Confirm that controller probes
  resolve to the HTTPS port.
- For Grafana, check the `monitoring-grafana` Deployment and confirm that
  the `sre-dashboards` ConfigMap and `sre-grafana-admin` Secret exist in
  `monitoring`. Use the [access guide](operations.md#inspect-metrics-and-dashboards)
  to check the SRE folder and confirm the cluster health panels show data.
- For `observability`, check the PrometheusRule CRD, operator, metrics
  exporter and Prometheus availability. Inspect the [alert runbook](replicas.md).
- For managed services, verify the [bootstrap APIs](../../infrastructure/bootstrap/README.md)
  and [collector and driver status](../../infrastructure/gke/README.md#gateway-api-and-managed-observability).
  Check capacity and the accepted GatewayClass before retrying.
- For the sample, inspect `kubectl -n default get hpa,pdb,cronjob,jobs`.
  The network policies can be synced before the rest of the sample, and
  the platform rules before the sample SLOs.

Start with the first failed phase. Fix or revert the
change on main and start a fresh approved `apply`. Verify the selected
commit and all five children. Review obsolete resources separately.
Automatic pruning is off.

If the cluster is no longer needed, follow the [teardown procedure][destroy].

[workflow]: https://github.com/allistera/sre/actions/workflows/kubernetes-deployment.yml
[connect]: ../../infrastructure/gke/README.md#connect-and-inspect-applications-locally
[destroy]: ../deployment.md#drift-and-teardown
