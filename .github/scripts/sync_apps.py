"""Sync the reviewed App of Apps revision using the workflow's kubeconfig."""

import argparse
import re
import subprocess
from pathlib import Path


def sync(name):
    subprocess.run(["argocd", "app", "sync", name, "--core", "--timeout", "600"],
                   check=True)
    subprocess.run(["argocd", "app", "wait", name, "--core", "--sync",
                    "--health", "--operation", "--timeout", "600"], check=True)


def policy_files(directory):
    files = []
    for path in sorted(directory.rglob("*.yaml")):
        if path.is_symlink():
            raise SystemExit(f"Refusing to deploy a symlink: {path}")
        if not path.is_file():
            continue
        lines = (line.strip() for line in path.read_text().splitlines())
        if any(line not in ("", "---", "...") and not line.startswith("#")
               for line in lines):
            files.extend(["-f", str(path)])
    return files


def deploy(revision, directory=Path("kubernetes-policies")):
    if not re.fullmatch("[0-9a-f]{40}", revision):
        raise SystemExit("Expected a full Git commit SHA")
    files = policy_files(directory)
    bootstrap = Path("kubernetes-deployments/argocd")
    root = (bootstrap / "root.yaml").read_text().replace("__REVISION__", revision)
    subprocess.run(["kubectl", "apply", "-f", str(bootstrap / "projects.yaml")],
                   check=True)
    subprocess.run(["kubectl", "apply", "-f", "-"], input=root, text=True, check=True)
    sync("sre")
    sync("kyverno")
    subprocess.run(["kubectl", "wait", "--for=condition=Established",
                    "crd/validatingpolicies.policies.kyverno.io",
                    "crd/clusterpolicies.kyverno.io", "--timeout=2m"], check=True)
    subprocess.run(["kubectl", "-n", "kyverno", "rollout", "status",
                    "deployment/kyverno-admission-controller", "--timeout=5m"],
                   check=True)
    sync("monitoring")
    subprocess.run(["kubectl", "wait", "--for=condition=Established",
                    "crd/prometheusrules.monitoring.coreos.com",
                    "crd/prometheuses.monitoring.coreos.com",
                    "crd/servicemonitors.monitoring.coreos.com", "--timeout=2m"],
                   check=True)
    for name in ("monitoring-operator", "monitoring-kube-state-metrics"):
        subprocess.run(["kubectl", "-n", "monitoring", "rollout", "status",
                        f"deployment/{name}", "--timeout=5m"], check=True)
    subprocess.run(["kubectl", "-n", "monitoring", "wait", "--for=condition=Available",
                    "prometheus.monitoring.coreos.com/monitoring", "--timeout=5m"],
                   check=True)
    if not files:
        print("No populated policies. Skipping policy sync.")
        return

    subprocess.run(["kubectl", "apply", "--server-side", "--dry-run=server",
                    "--namespace=default", "--field-manager=argocd-controller", *files],
                   check=True)
    sync("policies")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("revision")
    deploy(parser.parse_args().revision)
