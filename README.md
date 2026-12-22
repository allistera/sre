# GKE Standard with Argo CD, Kyverno and Prometheus

[![Checks on main][badge]][ci]

Terraform provisions a regional Google Kubernetes Engine (GKE) Standard
cluster. Argo CD deploys Kyverno policies, Prometheus alerts and Grafana
dashboards. The policies audit workloads in `default` without blocking
admission.

[Architecture](docs/architecture.md) · [Deployment](docs/deployment.md) ·
[Policy catalogue](docs/policies.md) · [Operations][ops] ·
[Contributing](CONTRIBUTING.md)

[ops]: docs/runbooks/operations.md

```mermaid
flowchart TD
    A[1. Foundation - regional GKE] --> B[2. Automation - Argo CD]
    B --> C[3. Security - network policies, admission and Secret Manager]
    C --> D[4. Connectivity - Gateway API, ExternalDNS and Certificate Manager]
    D --> E[5. Observability - Prometheus, Grafana, OpenTelemetry and alerts]
    E --> F[6. Reliability - HPA, PDB, probes and SLOs]
    F -.-> G[7. Optional advanced capabilities]
```

## Getting started

1. Review [cluster sizing and costs](infrastructure/gke/README.md).
   The default pool typically runs three billable workers.
2. Complete the [one-time bootstrap](infrastructure/bootstrap/README.md).
3. Follow the [deployment guide](docs/deployment.md) to preview the plan,
   approve a rollout, inspect the result or tear down the cluster.
4. Open [Headlamp](docs/runbooks/operations.md#open-headlamp) or
   [Grafana](docs/runbooks/operations.md#inspect-metrics-and-dashboards)
   using a local port forward.

Pull requests and pushes to `main` only run checks. To validate a change
locally, install the [development tools](CONTRIBUTING.md#requirements)
and run `make check`. This does not provision infrastructure.

## Repository layout

| Path | Purpose |
| --- | --- |
| [infrastructure/](infrastructure/) | Bootstrap and GKE Terraform roots |
| [platform/](platform/) | Argo CD applications and controller settings |
| [policies/](policies/) | Kyverno audit rules |
| [sample/](sample/) | Internal HTTP service and readiness example |
| [observability/](observability/) | Prometheus alerts, SLOs and scores |
| [dashboards/](dashboards/) | Five provisioned Grafana dashboards |
| [scripts/](scripts/) | Planning, validation and rollout automation |
| [tests/](tests/) | Policy fixtures, alert scenarios and automation tests |
| [docs/runbooks/](docs/runbooks/) | Rollout and alert troubleshooting |

[badge]: https://github.com/allistera/sre/actions/workflows/ci.yml/badge.svg?branch=main
[ci]: https://github.com/allistera/sre/actions/workflows/ci.yml
