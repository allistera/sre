"""Sync the reviewed App of Apps revision using the workflow's kubeconfig."""

import argparse
import json
import re
import secrets
import subprocess
from pathlib import Path


def sync(name):
    subprocess.run(["argocd", "app", "sync", name, "--core", "--timeout", "600"],
                   check=True)
    subprocess.run(["argocd", "app", "wait", name, "--core", "--sync",
                    "--health", "--operation", "--timeout", "600"], check=True)


def manifest_files(directory):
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


def bootstrap(revision):
    if not re.fullmatch("[0-9a-f]{40}", revision):
        raise SystemExit("Expected a full Git commit SHA")
    directory = Path("platform/argocd")
    root = (directory / "root.yaml").read_text().replace("__REVISION__", revision)
    subprocess.run(["kubectl", "apply", "-f", str(directory / "projects.yaml")],
                   check=True)
    subprocess.run(["kubectl", "apply", "-f", "-"], input=root, text=True, check=True)
    sync("sre")


def start_kyverno():
    sync("kyverno")
    subprocess.run(["kubectl", "wait", "--for=condition=Established",
                    "crd/validatingpolicies.policies.kyverno.io",
                    "crd/imagevalidatingpolicies.policies.kyverno.io",
                    "crd/clusterpolicies.kyverno.io", "--timeout=2m"], check=True)
    subprocess.run(["kubectl", "-n", "kyverno", "rollout", "status",
                    "deployment/kyverno-admission-controller", "--timeout=5m"],
                   check=True)


def ensure_grafana_admin():
    # Argo CD re-renders Helm on refresh. Generate the password only once.
    def exists(*args):
        return subprocess.run(["kubectl", "get", *args, "--ignore-not-found", "-o", "name"],
                              capture_output=True, check=True).stdout

    if not exists("namespace", "monitoring"):
        subprocess.run(["kubectl", "create", "namespace", "monitoring"], check=True)
    if not exists("secret", "sre-grafana-admin", "-n", "monitoring"):
        secret = {
            "apiVersion": "v1", "kind": "Secret",
            "metadata": {"name": "sre-grafana-admin", "namespace": "monitoring"},
            "stringData": {"admin-user": "admin", "admin-password": secrets.token_urlsafe(32)},
        }
        subprocess.run(["kubectl", "create", "-f", "-"], input=json.dumps(secret),
                       text=True, capture_output=True, check=True)


def start_monitoring():
    ensure_grafana_admin()
    sync("monitoring")
    subprocess.run(["kubectl", "wait", "--for=condition=Established",
                    "crd/prometheusrules.monitoring.coreos.com",
                    "crd/prometheuses.monitoring.coreos.com",
                    "crd/servicemonitors.monitoring.coreos.com", "--timeout=2m"],
                   check=True)
    for name in ("monitoring-operator", "monitoring-kube-state-metrics", "monitoring-grafana"):
        subprocess.run(["kubectl", "-n", "monitoring", "rollout", "status",
                        f"deployment/{name}", "--timeout=5m"], check=True)
    subprocess.run(["kubectl", "-n", "monitoring", "wait", "--for=condition=Available",
                    "prometheus.monitoring.coreos.com/monitoring", "--timeout=5m"],
                   check=True)


def sync_manifests(name, files):
    if not files:
        print(f"No populated manifests. Skipping {name} sync.")
        return

    subprocess.run(["kubectl", "apply", "--server-side", "--dry-run=server",
                    "--namespace=default", "--field-manager=argocd-controller", *files],
                   check=True)
    sync(name)


def deploy(revision, policies=Path("policies"), observability=Path("observability")):
    # Reject unsafe inputs before making any changes.
    branches = [
        ("policies", start_kyverno, manifest_files(policies)),
        ("observability", start_monitoring, manifest_files(observability)),
    ]
    bootstrap(revision)
    failed = []
    for name, start, files in branches:
        try:
            start()
            sync_manifests(name, files)
        except subprocess.CalledProcessError as error:
            # A controller outage must not block the unrelated application.
            print(f"{name} failed at {error.cmd[0]} (exit {error.returncode})")
            failed.append(name)
    if failed:
        raise SystemExit("Failed application rollout: " + ", ".join(failed))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("revision")
    sample = manifest_files(Path("sample"))
    deploy(parser.parse_args().revision)
    sync_manifests("sample", sample)
