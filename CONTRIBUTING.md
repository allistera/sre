# Contributing

Work on a branch from main. Keep each change focused and include the
expected behaviour, checks and rollout implications in the pull request.

## Requirements

Use GNU Make, Bash, Git, Go, Python 3, pipx, jq and Node.js 24 with npm.
Match the [CI tool versions](scripts/install_tools.sh) for Helm 4.3.3,
kubeconform 0.8.0, Kyverno CLI 1.20.0 and promtool 3.17.0. Use Terraform
1.17.3 and TFLint 0.66.0. The installer targets Linux x86-64 GitHub runners.
The Makefile pins actionlint, zizmor, yamllint, ShellCheck, Ruff and
markdownlint-cli2. [Ruff](ruff.toml) and [zizmor](.github/zizmor.yml)
read their rules from the repository.

Run from a clean checkout. The checks download dependencies and schemas.
They need no cloud credentials. Keep state, plans and variable overrides
out of commits. Keep test fixtures outside deployable directories.

## Commands

| Command | Purpose |
| --- | --- |
| `make lint` | Check workflows, scripts, Markdown, Terraform and charts |
| `make validate` | Validate both Terraform roots and Kubernetes manifests |
| `make render` | Inspect validated Helm output in `.build/rendered/` |
| `make scorecard` | Score the sample and check critical policies |
| `make test-policies` | Evaluate Kyverno fixtures |
| `make test-alerts` | Check alert timing, scope and recovery |
| `make test` | Run automation, Terraform, policy and alert tests |
| `make check` | Run all checks |

[CI](.github/workflows/ci.yml) runs the same targets by job. Terraform
tests mock Google Cloud. Automation tests mock external commands.
Review live results after an approved [deployment](docs/deployment.md).

## Adding a policy

1. Place a `.yaml` manifest in the appropriate [category](policies/).
   Start with `Audit`, match the intended application namespace and avoid
   system namespaces. Keep the filename and policy name aligned.
2. Check [project permissions](platform/argocd/projects.yaml) and controller
   prerequisites. Native admission policies need bindings. Check access to
   any resources read by a rule.
3. Add pass, fail and out-of-scope cases to [the suite][tests]. Include
   representative inputs and any mock cluster objects. Document the
   rationale and remediation in the [catalogue](docs/policies.md).

## Adding an alert

Add a PrometheusRule in [observability/alerts](observability/alerts/) with
namespace `default` and label `release: monitoring`. Use one rule resource
per file. Reference that filename in a [promtool test](tests/observability/)
and cover the firing delay and recovery. Link a [runbook](docs/runbooks/)
explaining diagnosis and verification.

## Changing platform components

Pin upstream charts in the [application templates][templates] and read values
from the dispatched revision. Update Argo CD's [chart version][version]
and matching CLI checksum together. Review project permissions, extend
[validation](scripts/validate_apps.py) and add health checks in
[sync order](scripts/sync_apps.py). Keep controller changes separate from
Terraform state migrations.

[Dependabot](.github/dependabot.yml) checks Actions and Terraform weekly
for non-major updates. Review chart versions, CLI checksums and Headlamp
plugin checksums manually.

[tests]: tests/policies/kyverno-test.yaml
[templates]: platform/applications/templates/
[version]: platform/argocd/chart-version
