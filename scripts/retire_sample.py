"""Retire only the former SRE sample during an approved application rollout."""

import json
import subprocess
import time

REPO = "https://github.com/allistera/sre.git"
DESTINATION = {"namespace": "default", "server": "https://kubernetes.default.svc"}
PROJECT = ("argocd", "appprojects.argoproj.io", "sample")
# Namespace, resource, name, Argo CD owner. Delete the project last as a retry marker.
TARGETS = (
    ("argocd", "applications.argoproj.io", "sample", "sre"),
    ("default", "prometheusrules.monitoring.coreos.com", "sample-slos", "observability"),
    ("monitoring", "servicemonitors.monitoring.coreos.com", "sample", "monitoring"),
    ("default", "deployments.apps", "sample", "sample"),
    ("default", "services", "sample", "sample"),
    ("default", "poddisruptionbudgets.policy", "sample", "sample"),
    ("default", "networkpolicies.networking.k8s.io", "sample-monitoring", "sample"),
    ("default", "networkpolicies.networking.k8s.io", "sample-default-deny", "sample"),
    ("default", "configmaps", "sample-server", "sample"),
)


def get(namespace, resource, name):
    result = subprocess.run(["kubectl", "-n", namespace, "get", resource, name,
                             "--ignore-not-found", "-o", "json", "--request-timeout=15s"],
                            capture_output=True, text=True, check=True)
    return json.loads(result.stdout) if result.stdout.strip() else None


def inventory():
    project = get(*PROJECT)
    if not project:
        return []
    spec = project["spec"]
    annotations = project["metadata"].get("annotations", {})
    applied = json.loads(annotations.get("kubectl.kubernetes.io/last-applied-configuration", "{}"))
    if (applied.get("spec") != spec or spec.get("sourceRepos") != [REPO]
            or spec.get("destinations") != [DESTINATION]
            or project["metadata"].get("finalizers")):
        raise SystemExit("Unexpected sample project configuration. Review before retiring it.")
    apps = subprocess.run(["kubectl", "-n", "argocd", "get", "applications.argoproj.io",
                           "-o", "json", "--request-timeout=15s"],
                          capture_output=True, text=True, check=True)
    if any(app["spec"].get("project") == "sample" and app["metadata"]["name"] != "sample"
           for app in json.loads(apps.stdout)["items"]):
        raise SystemExit("Another application uses the sample project.")

    plan = []
    for namespace, resource, name, owner in TARGETS:
        obj = get(namespace, resource, name)
        if not obj:
            continue
        metadata = obj["metadata"]
        group = resource.partition(".")[2]
        tracking = f'{owner}:{group}/{obj["kind"]}:{namespace}/{name}'
        if metadata.get("annotations", {}).get("argocd.argoproj.io/tracking-id") != tracking:
            raise SystemExit(f"Refusing to remove unowned {namespace}/{resource}/{name}")
        if obj["kind"] == "Application":
            app = obj["spec"]
            source = app.get("source", {})
            if (app.get("project") != "sample" or app.get("destination") != DESTINATION
                    or source.get("repoURL") != REPO or source.get("path") != "sample"
                    or app.get("sources") or metadata.get("finalizers")):
                raise SystemExit("Unexpected sample Application or cascading finalizer.")
        plan.append((resource, obj))
    plan.append((PROJECT[1], project))
    return plan


def remove(resource, obj):
    metadata = obj["metadata"]
    ns, name = metadata["namespace"], metadata["name"]
    prefix = "apis" if "/" in obj["apiVersion"] else "api"
    uri = f'/{prefix}/{obj["apiVersion"]}/namespaces/{ns}/{resource.split(".")[0]}/{name}'
    # Never delete a replacement that appeared after the ownership check.
    options = {"apiVersion": "v1", "kind": "DeleteOptions", "propagationPolicy": "Foreground",
               "preconditions": {"uid": metadata["uid"]}}
    print(f"Retiring {ns}/{resource}/{name}", flush=True)
    subprocess.run(["kubectl", "delete", "--raw", uri, "-f", "-", "--request-timeout=30s"],
                   input=json.dumps(options), text=True, capture_output=True, check=True)
    deadline = time.monotonic() + 120
    while get(ns, resource, name):
        if time.monotonic() >= deadline:
            raise SystemExit(f"Timed out waiting for {ns}/{resource}/{name}")
        time.sleep(2)


if __name__ == "__main__":
    for target in inventory():
        remove(*target)
