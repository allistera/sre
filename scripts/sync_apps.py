"""Sync the reviewed App of Apps revision using the workflow's kubeconfig."""

import argparse
import json
import re
import secrets
import subprocess
from pathlib import Path


def sync(name, resource=None):
    command = ["argocd", "app", "sync", name, "--core", "--timeout", "600"]
    if resource:
        # A selective sync waits for its operation. The full app is still pending.
        subprocess.run([*command, "--resource", resource], check=True)
        return
    subprocess.run(command, check=True)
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


def start_hubble_ui():
    kubectl = ["kubectl", "-n", "gke-managed-dpv2-observability"]
    subprocess.run([*kubectl, "wait", "--for=create", "deployment/hubble-relay",
                    "--timeout=10m"], check=True)
    subprocess.run([*kubectl, "rollout", "status", "deployment/hubble-relay",
                    "--timeout=5m"], check=True)
    subprocess.run([*kubectl, "apply", "--server-side", "-f", "platform/hubble-ui/ui.yaml"],
                   check=True)
    subprocess.run([*kubectl, "rollout", "status", "deployment/hubble-ui",
                    "--timeout=5m"], check=True)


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


def sample_preflight(files, deployment):
    # Match RespectIgnoreDifferences on updates. The HPA may own replicas.
    count = subprocess.run(
        ["kubectl", "-n", "default", "get", "deployment/sample", "--ignore-not-found",
         "-o", "jsonpath={.spec.replicas}"], capture_output=True, text=True, check=True,
    ).stdout.strip()
    if not count:
        return files, None
    patch = json.dumps({"spec": {"replicas": int(count)}})
    manifest = subprocess.run(["kubectl", "patch", "--local", "-f", str(deployment),
                               "--type=merge", "-p", patch, "-o", "json"],
                              capture_output=True, text=True, check=True).stdout
    return ["-" if path == str(deployment) else path for path in files], manifest


def sync_manifests(name, files, resource=None, deployment=None):
    if not files:
        print(f"No populated manifests. Skipping {name} sync.")
        return

    manifest = None
    if deployment:
        files, manifest = sample_preflight(files, deployment)
    subprocess.run(["kubectl", "apply", "--server-side", "--dry-run=server",
                    "--namespace=default", "--field-manager=argocd-controller", *files],
                   input=manifest, text=True, check=True)
    sync(name, resource)


def deploy(phase, revision, policies=Path("policies"), observability=Path("observability"),
           sample=Path("sample")):
    # Validate the complete checkout before changing the root or any child.
    policy_files = manifest_files(policies)
    alert_files = manifest_files(observability)
    sample_files = manifest_files(sample)
    if phase == "automation":
        bootstrap(revision)
    elif phase == "security":
        start_kyverno()
        sync_manifests("policies", policy_files)
        sync_manifests("sample", ["-f", str(sample / "network-policies.yaml")],
                       "networking.k8s.io:NetworkPolicy:*")
        subprocess.run(["kubectl", "-n", "default", "get", "networkpolicy/sample-default-deny",
                        "networkpolicy/sample-monitoring", "networkpolicy/sample-synthetic", "-o", "name"], check=True)
    elif phase == "observability":
        start_hubble_ui()
        start_monitoring()
        # Avoid charging a fresh deployment's startup against the sample SLOs.
        sync_manifests("observability", alert_files, "!monitoring.coreos.com:PrometheusRule:sample-slos")
    elif phase == "reliability":
        sync_manifests("sample", sample_files, deployment=sample / "deployment.yaml")
        sync_manifests("observability", alert_files)
    else:
        raise SystemExit("Unknown deployment phase")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("automation", "security", "observability", "reliability"))
    parser.add_argument("revision")
    args = parser.parse_args()
    deploy(args.phase, args.revision)
