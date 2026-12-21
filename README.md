# GKE Standard with Argo CD, Kyverno and Prometheus

[![Checks on main][badge]][ci]

Terraform provisions a regional Google Kubernetes Engine (GKE) Standard
cluster. Argo CD deploys Kyverno policies and Prometheus alerts. The
policies audit workloads in `default` without blocking admission.

[Architecture](docs/architecture.md) · [Deployment](docs/deployment.md) ·
[Policy catalogue](docs/policies.md) · [Contributing](CONTRIBUTING.md)

```mermaid
flowchart TD
    A[Google Cloud bootstrap] --> B[Approved Terraform apply]
    B --> C[GKE Standard]
    C --> D[Argo CD root application]
    D --> K[Kyverno]
    D --> M[Prometheus Operator]
    K --> P[Admission policies]
    M --> R[Readiness alerts]
```

## Getting started

1. Review [cluster sizing and costs](infrastructure/gke/README.md).
   The default pool typically runs three billable workers.
2. Complete the [one-time bootstrap](infrastructure/bootstrap/README.md).
3. Follow the [deployment guide](docs/deployment.md) to preview the plan,
   approve a rollout, inspect the result or tear down the cluster.

Pull requests and pushes to `main` only run checks. To validate a change
locally, install the [development tools](CONTRIBUTING.md#requirements)
and run `make check`. This does not provision infrastructure.

## Repository layout

| Path | Purpose |
| --- | --- |
| [infrastructure/](infrastructure/) | Bootstrap and GKE Terraform roots |
| [platform/](platform/) | Argo CD applications and controller settings |
| [policies/](policies/) | Kyverno audit rules |
| [observability/](observability/) | Prometheus alert definitions |
| [scripts/](scripts/) | Planning, validation and rollout automation |
| [tests/](tests/) | Policy fixtures, alert scenarios and automation tests |
| [docs/runbooks/](docs/runbooks/) | Rollout and alert troubleshooting |

[badge]: https://github.com/allistera/sre/actions/workflows/ci.yml/badge.svg?branch=main
[ci]: https://github.com/allistera/sre/actions/workflows/ci.yml
