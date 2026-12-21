# Replica availability alerts

These [rules](../../observability/alerts/production-readiness-alerts.yaml)
watch the `default` namespace. A warning fires after ten continuous minutes
below the desired count. Alerts are visible inside Prometheus.

- **DeploymentReplicasUnavailable** means available replicas are below
  desired replicas. Check rollout progress and readiness.
- **StatefulSetReplicasNotReady** means ready replicas are below desired
  replicas. Check the first unready ordinal and its storage.

## Investigate

Use the [cluster connection guide][connect] and confirm the active context.
Replace `NAME` and `POD` with the affected workload and Pod. Use the command
for the workload kind shown in the alert.

```sh
kubectl -n default describe deployment NAME
kubectl -n default describe statefulset NAME
kubectl -n default get pods,pvc
kubectl -n default describe pod POD
kubectl -n default get events --sort-by=.metadata.creationTimestamp
```

Check for unavailable nodes, unschedulable requests, failed image pulls,
probe failures, unbound volumes and restarts. Correct the responsible
manifest or revert the faulty release through its owning deployment path.
Avoid deleting a StatefulSet volume during recovery.

## Verify recovery

Confirm the available or ready count matches the desired count. Open
[Prometheus alerts](http://localhost:9090/alerts) while forwarding the
internal service and verify the alert returns to inactive.

```sh
kubectl -n default get deployments,statefulsets
kubectl -n default get prometheusrule production-readiness-alerts
kubectl -n monitoring port-forward service/monitoring-prometheus 9090:9090
```

If the rule is missing, check the `observability` application and its
`release: monitoring` rule label. If the rule exists but returns no data,
check the kube-state-metrics target and confirm that the workload's
namespace label is preserved. Missing series can also clear an alert.

[connect]: ../../infrastructure/gke/README.md#connect-and-inspect-applications-locally
