# /// script
# dependencies = ["PyYAML==6.0.3"]
# ///
"""Verify a rollout without printing cluster objects, logs or API errors."""

import json
import os
import subprocess
import sys
import time
import uuid
from collections import Counter
from contextlib import ExitStack, contextmanager
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import ProxyHandler, build_opener

import yaml


def summary(line):
    print(line, flush=True)
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as stream:
            print(line, file=stream)


def kubectl(*args, data=None):
    return subprocess.run(["kubectl", "--request-timeout=15s", *args],
                          input=data, capture_output=True, text=True,
                          timeout=25, check=True).stdout


def items(resource, namespace=None):
    scope = ["-n", namespace] if namespace else []
    return json.loads(kubectl(*scope, "get", resource, "-o", "json"))["items"]


def verify(label, check, timeout=240):
    deadline = time.monotonic() + timeout
    while True:
        try:
            if check():
                summary(f"- Passed — {label}")
                return
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            pass
        if time.monotonic() >= deadline:
            summary(f"- Failed — {label}")
            raise SystemExit("Deployment verification failed")
        time.sleep(10)


def nodes_ready(nodes):
    return bool(nodes) and all(any(
        c["type"] == "Ready" and c["status"] == "True"
        for c in n["status"].get("conditions", [])) for n in nodes)


def apps_ready(apps):
    expected = {"sre", "policies", "kyverno", "monitoring", "observability"}
    return expected <= {a["metadata"]["name"] for a in apps} and all(
        a.get("status", {}).get("sync", {}).get("status") == "Synced" and
        a.get("status", {}).get("health", {}).get("status") == "Healthy" for a in apps)


def controllers_ready():
    ready = {d["metadata"]["name"] for d in items("deployments", "kyverno")
             if d.get("status", {}).get("availableReplicas", 0) >= d["spec"]["replicas"] > 0}
    return all(f"kyverno-{name}-controller" in ready
               for name in ("admission", "background", "cleanup", "reports"))


def policies_ready():
    installed = {p["metadata"]["name"]: p for kind in (
        "validatingpolicies", "imagevalidatingpolicies")
        for p in items(kind + ".policies.kyverno.io")}
    for path in Path("policies").rglob("*.yaml"):
        obj = yaml.safe_load(path.read_text())
        policy = installed.get(obj["metadata"]["name"])
        if not policy or policy["kind"] != obj["kind"]:
            return False
        if policy["spec"]["validationActions"] != ["Audit"]:
            return False
        if any(c["type"] == "Ready" and c["status"] != "True"
               for c in policy.get("status", {}).get("conditions", [])):
            return False
    return bool(installed)


def reports_ok(reports, probe_uid, compliant_uid):
    outcomes = {probe_uid: set(), compliant_uid: set()}
    for report in reports:
        uid = report.get("scope", {}).get("uid")
        if uid in outcomes:
            outcomes[uid].update((r["policy"], r["result"]) for r in report.get("results", []))
    return (("require-minimum-replicas", "fail") in outcomes[probe_uid]
            and ("require-minimum-replicas", "pass") in outcomes[compliant_uid]
            and not any(result in ("fail", "error") for _, result in outcomes[compliant_uid]))


@contextmanager
def audit_probe():
    # Paused Deployments exercise admission and reporting without starting Pods.
    name = "audit-check-" + uuid.uuid4().hex[:12]
    fixtures = Path("tests/policies")
    context = yaml.safe_load((fixtures / "cluster-resources.yaml").read_text())
    with ExitStack() as cleanup:
        def create(obj):
            created = json.loads(kubectl("-n", "default", "create", "-f", "-", "-o", "json",
                                         data=json.dumps(obj)))
            cleanup.callback(kubectl, "-n", "default", "delete",
                             obj["kind"].lower() + "/" + obj["metadata"]["name"],
                             "--ignore-not-found")
            return created["metadata"]["uid"]

        selectors = {"NetworkPolicy": "podSelector", "PodDisruptionBudget": "selector"}
        for obj in context["spec"]["resources"]:
            if obj["kind"] in selectors:
                obj["metadata"]["name"] = name
                obj["spec"][selectors[obj["kind"]]] = {"matchLabels": {"audit-check": name}}
                create(obj)

        probe = yaml.safe_load((fixtures / "compliant/deployment.yaml").read_text())
        spec = probe["spec"]
        spec["paused"] = True
        pod = spec["template"]
        # Use the pinned public image so the probe does not require a GHCR signature.
        pod["spec"]["containers"][0]["image"] = (
            "docker.io/library/python@sha256:"
            "f184ac0582d6fbb935f7398493e0e2dc0a378afb0ee0ce9fe9cf42529e419f76")
        uids = []
        for suffix, replicas in (("", 2), ("-fail", 0)):
            probe["metadata"]["name"] = name + suffix
            spec["replicas"] = replicas
            labels = {"app": name + suffix}
            spec["selector"]["matchLabels"] = labels
            pod["metadata"]["labels"] = {**labels, "audit-check": name}
            pod["spec"]["topologySpreadConstraints"][0]["labelSelector"]["matchLabels"] = labels
            uids.append(create(probe))
        verify("Compliant and failing Deployment audit reports", lambda: reports_ok(
            items("policyreports.wgpolicyk8s.io", "default"), uids[1], uids[0]), timeout=360)
        yield name


@contextmanager
def forward(namespace, service, port):
    with subprocess.Popen(["kubectl", "-n", namespace, "port-forward", "--address=127.0.0.1",
                           "service/" + service, f"1{port}:{port}"],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as process:
        try:
            def fetch(path):
                if process.poll() is not None:
                    raise SystemExit(f"Port forward failed for {service}")
                with build_opener(ProxyHandler({})).open(
                        f"http://127.0.0.1:1{port}{path}", timeout=8) as response:
                    return response.read()
            yield fetch
        finally:
            if process.poll() is None:
                process.terminate()


def prometheus_ready(fetch, workload):
    def api(path):
        result = json.loads(fetch("/api/v1/" + path))
        return result["data"] if result["status"] == "success" else {}
    expected = {g["name"]: {r.get("alert") or r["record"] for r in g["rules"]}
                for p in Path("observability/alerts").glob("*.yaml")
                for g in yaml.safe_load(p.read_text())["spec"]["groups"]}
    loaded = {g["name"]: {r["name"] for r in g["rules"] if r["health"] == "ok"}
              for g in api("rules").get("groups", [])}
    if not all(names <= loaded.get(group, set()) for group, names in expected.items()):
        return False
    for expression in ('up{service="monitoring-grafana"} == 1',
                       'kube_node_info', 'sre_application{application="sre"}',
                       f'sre:readiness_score{{workload="{workload}"}}',
                       'container_cpu_usage_seconds_total{namespace="monitoring"}'):
        if not api("query?" + urlencode({"query": expression})).get("result"):
            return False
    return True


def diagnostics():
    summary("### Failure diagnostics")
    for ns in ("argocd", "kyverno", "monitoring", "default"):
        try:
            pods = items("pods", ns)
            reasons = Counter()
            for pod in pods:
                for container in pod.get("status", {}).get("containerStatuses", []):
                    if not container.get("ready"):
                        reason = container["state"].get("waiting", {}).get("reason")
                        reasons[reason if reason in (
                            "CrashLoopBackOff", "ImagePullBackOff", "ErrImagePull",
                            "CreateContainerConfigError", "ContainerCreating") else "Other"] += 1
            pending = sum(p.get("status", {}).get("phase") == "Pending" for p in pods)
            summary(f"- {ns} — {pending} pending Pods, unready containers {dict(reasons)}")
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            summary(f"- {ns} — diagnostics unavailable")


def main():
    summary("### Deployment report")
    verify("All workers ready", lambda: nodes_ready(items("nodes")))
    verify("All Argo CD applications healthy and synced",
           lambda: apps_ready(items("applications.argoproj.io", "argocd")))
    verify("Kyverno controllers available", controllers_ready)
    verify("Expected audit policies installed", policies_ready)
    with audit_probe() as workload, forward("monitoring", "monitoring-prometheus", 9090) as fetch:
        verify("Prometheus targets, workload metrics and rules",
               lambda: prometheus_ready(fetch, workload), 420)


if __name__ == "__main__":
    try:
        diagnostics() if "--diagnostics" in sys.argv else main()
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        raise SystemExit(f"Cluster check failed ({type(error).__name__})") from None
