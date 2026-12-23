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
from contextlib import contextmanager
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
    expected = {"sre", "sample", "policies", "kyverno", "monitoring", "observability", "hubble-ui"}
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


def reports_ok(reports, probe_uid, sample_uid):
    outcomes = {probe_uid: set(), sample_uid: set()}
    for report in reports:
        uid = report.get("scope", {}).get("uid")
        if uid in outcomes:
            outcomes[uid].update((r["policy"], r["result"]) for r in report.get("results", []))
    return (("require-minimum-replicas", "fail") in outcomes[probe_uid]
            and ("require-minimum-replicas", "pass") in outcomes[sample_uid]
            and not any(result in ("fail", "error") for _, result in outcomes[sample_uid]))


def audit_probe():
    sample = json.loads(kubectl("-n", "default", "get", "deployment/sample", "-o", "json"))
    name = "audit-check-" + uuid.uuid4().hex[:12]
    probe = yaml.safe_load(Path("sample/deployment.yaml").read_text())
    probe["metadata"]["name"] = name
    probe["spec"]["replicas"] = 0
    probe["spec"]["selector"]["matchLabels"]["app"] = name
    probe["spec"]["template"]["metadata"]["labels"]["app"] = name
    created = json.loads(kubectl("-n", "default", "create", "-f", "-", "-o", "json",
                                 data=json.dumps(probe)))
    try:
        verify("Compliant and failing Deployment audit reports", lambda: reports_ok(
            items("policyreports.wgpolicyk8s.io", "default"),
            created["metadata"]["uid"], sample["metadata"]["uid"]), timeout=360)
    finally:
        kubectl("-n", "default", "delete", "deployment/" + name, "--ignore-not-found")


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


def scaling_ready(hpa, budget):
    active = any(c["type"] == "ScalingActive" and c["status"] == "True"
                 for c in hpa.get("status", {}).get("conditions", []))
    status = budget.get("status", {})
    return (active and status.get("currentHealthy", 0) >= 2
            and status.get("disruptionsAllowed", 0) >= 1)


def prometheus_ready(fetch, started):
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
                       'up{service="sample"} == 1', 'sample_requests_total > 0',
                       'sre:sample_available == 1',
                       'kube_cronjob_status_last_successful_time{namespace="default",'
                       'cronjob="sample-synthetic"} >= ' + str(started),
                       'kube_node_info', 'sre_application{application="sre"}',
                       'sre:readiness_score{workload="sample"}',
                       'container_cpu_usage_seconds_total{namespace="default"}'):
        if not api("query?" + urlencode({"query": expression})).get("result"):
            return False
    return True


def diagnostics():
    summary("### Failure diagnostics")
    for ns in ("argocd", "kyverno", "external-dns", "gmp-system", "gke-managed-otel", "monitoring", "default"):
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
    started = int(time.time())
    summary("### Deployment report")
    verify("All workers ready", lambda: nodes_ready(items("nodes")))
    verify("All Argo CD applications healthy and synced",
           lambda: apps_ready(items("applications.argoproj.io", "argocd")))
    verify("Kyverno controllers available", controllers_ready)
    verify("Expected audit policies installed", policies_ready)
    verify("Sample HPA active and disruption budget allows maintenance", lambda: scaling_ready(
        json.loads(kubectl("-n", "default", "get", "hpa/sample", "-o", "json")),
        json.loads(kubectl("-n", "default", "get", "pdb/sample", "-o", "json"))))
    with forward("default", "sample", 8080) as fetch:
        verify("Sample HTTP response", lambda: fetch("/") == b"sample ready\n", 60)
    audit_probe()
    with forward("monitoring", "monitoring-prometheus", 9090) as fetch:
        verify("Prometheus targets, fresh Service probe, workload metrics and SLO rules",
               lambda: prometheus_ready(fetch, started), 420)
    summary("Phase 7 — Optional advanced capabilities skipped. Kyverno provides phase 3 audits.")


if __name__ == "__main__":
    try:
        diagnostics() if "--diagnostics" in sys.argv else main()
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        raise SystemExit(f"Cluster check failed ({type(error).__name__})") from None
