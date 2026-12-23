# /// script
# dependencies = ["PyYAML==6.0.3"]
# ///
"""Lint and render the bootstrap charts, then check their Kubernetes schemas."""

import argparse
import hashlib
import json
import re
import subprocess
import tempfile
from pathlib import Path

import yaml

DEPLOYMENTS = Path("platform")
KUBERNETES = "1.37.0"
ALERTS = Path("observability/alerts")


def render(chart, release, output, *options):
    options = ["--kube-version", KUBERNETES, "--namespace", release, *options]
    subprocess.run(["helm", "lint", chart, *options], check=True)
    with output.open("w") as stream:
        subprocess.run(["helm", "template", release, chart, "--include-crds", *options],
                       stdout=stream, check=True)


def upstream(work, chart, repo, version, release, values):
    subprocess.run(["helm", "pull", chart, "--repo", repo, "--version", version,
                    "--untar", "--untardir", work], check=True)
    output = work / f"{release}.yaml"
    render(work / chart, release, output, "--values", values)
    return output


HEADLAMP_PLUGINS = {"ai-assistant", "kyverno"}


def check_headlamp_plugins(pod):
    """Plugins come from pinned, checksum-verified releases and stay read-only."""
    init, = pod.get("initContainers", [])
    script = init["args"][0]
    installs = re.findall(r"^install (\S+) (\S+) \\\n\s+([0-9a-f]{64})$", script, re.M)
    if ("@sha256:" not in init["image"] or "sha256sum -c" not in script
            or {name for name, _, _ in installs} != HEADLAMP_PLUGINS
            or len(installs) != script.count("\ninstall ")
            or not script.startswith(
                "release=https://github.com/headlamp-k8s/plugins/releases/download\n")):
        raise SystemExit("Install Headlamp plugins from pinned official releases with checksums")
    mounts = {m["name"]: m for m in pod["containers"][0].get("volumeMounts", [])}
    plugins = mounts.get("plugins", {})
    if plugins.get("mountPath") != "/headlamp/plugins" or plugins.get("readOnly") is not True:
        raise SystemExit("Mount the Headlamp plugins directory read-only")


def check_headlamp(manifest):
    objects = [o for o in yaml.safe_load_all(manifest.read_text()) if o]
    service, = (o for o in objects if o["kind"] == "Service")
    deployment, = (o for o in objects if o["kind"] == "Deployment")
    policy, = (o for o in objects if o["kind"] == "NetworkPolicy")
    bindings = [o for o in objects if o["kind"] in {"ClusterRoleBinding", "RoleBinding"}]
    template = deployment["spec"]["template"]
    pod = template["spec"]
    selector = policy["spec"]["podSelector"]["matchLabels"]
    if (service["spec"]["type"] != "ClusterIP"
            or any(o["kind"] in {"Ingress", "HTTPRoute", "Secret"} for o in objects)
            or not selector.items() <= template["metadata"]["labels"].items()
            or "Ingress" not in policy["spec"]["policyTypes"] or policy["spec"].get("ingress")):
        raise SystemExit("Headlamp must stay private and accept only port-forwarded access")
    if (pod["serviceAccountName"] != "headlamp"
            or any("unsafe-use-service-account-token" in arg for arg in pod["containers"][0]["args"])):
        raise SystemExit("Headlamp must require user authentication and run as its own service account")
    check_headlamp_plugins(pod)
    roles = {"headlamp-viewer": "view", "headlamp-admin": "cluster-admin"}
    if len(bindings) != len(roles):
        raise SystemExit("Expected only the Headlamp viewer and admin bindings")
    for name, role in roles.items():
        account, = (o for o in objects if o["kind"] == "ServiceAccount" and o["metadata"]["name"] == name)
        binding, = (o for o in bindings if o["metadata"]["name"] == name)
        subject = {"kind": "ServiceAccount", "name": name, "namespace": "headlamp"}
        if (account["metadata"]["namespace"] != "headlamp" or account.get("automountServiceAccountToken") is not False
                or binding["kind"] != "ClusterRoleBinding" or binding["roleRef"]["name"] != role
                or binding["subjects"] != [subject]):
            raise SystemExit(f"Bind {role} only to {name} and disable automatic token mounting")


def check_kyverno(work, manifest):
    resources = [o for o in yaml.safe_load_all(manifest.read_text()) if o]
    crd = next(o for o in resources
               if o["metadata"]["name"] == "validatingpolicies.policies.kyverno.io")
    write_schema(work, crd["spec"], "v1")
    image = next(o for o in resources
                 if o["metadata"]["name"] == "imagevalidatingpolicies.policies.kyverno.io")
    write_schema(work, image["spec"], "v1")
    deployments = {
        obj["metadata"]["name"]: obj["spec"]
        for obj in resources if obj["kind"] == "Deployment"
    }
    for name in ("kyverno-admission-controller", "kyverno-cleanup-controller"):
        pod = deployments[name]["template"]["spec"]
        container = next(c for c in pod["containers"]
                         if any(p["name"] == "https" for p in c.get("ports", [])))
        if name == "kyverno-admission-controller":
            if (deployments[name]["replicas"] != 3
                    or container["resources"]["requests"]["cpu"] != "40m"):
                raise SystemExit("Expected three Kyverno admission replicas requesting 40m CPU each")
        ports = {p["name"]: p["containerPort"] for p in container["ports"]}
        for probe in ("startupProbe", "livenessProbe", "readinessProbe"):
            port = container[probe]["httpGet"]["port"]
            if ports.get(port, port) != ports["https"]:
                raise SystemExit(f"{name} {probe} targets {port}, expected HTTPS port {ports['https']}")


class MonitoringLoader(yaml.SafeLoader):
    """Prometheus CRDs use an unquoted equals sign in matcher enums."""


MonitoringLoader.add_constructor("tag:yaml.org,2002:value", MonitoringLoader.construct_scalar)


def check_monitoring(work, manifest, dashboards):
    objects = {(o["kind"], o["metadata"]["name"]): o
               for o in yaml.load_all(manifest.read_text(), Loader=MonitoringLoader) if o}
    prom = objects["Prometheus", "monitoring"]["spec"]
    monitor = objects["ServiceMonitor", "monitoring-kube-state-metrics"]
    check_dashboards(work, objects, dashboards)

    def check_selector(prefix, obj):
        metadata = obj["metadata"]
        namespace = prom[prefix + "NamespaceSelector"]["matchLabels"]
        selector = prom[prefix + "Selector"]["matchLabels"]
        if (namespace != {"kubernetes.io/metadata.name": metadata["namespace"]}
                or not selector.items() <= metadata["labels"].items()):
            raise SystemExit(f"Prometheus does not select {metadata['name']}")

    for (kind, _), obj in objects.items():
        if kind == "ServiceMonitor":
            check_selector("serviceMonitor", obj)
    if objects["Alertmanager", "monitoring"]["spec"]["configSecret"] != "sre-email":
        raise SystemExit("Missing email Secret reference")
    if not any(e["port"] == "http" and e.get("honorLabels")
               for e in monitor["spec"]["endpoints"]):
        raise SystemExit("Preserve the workload namespace on kube-state-metrics samples")

    for path in sorted(ALERTS.glob("*.yaml")):
        alerts = yaml.safe_load(path.read_text())
        check_selector("rule", alerts)
        rules = work / "rules.yaml"
        rules.write_text(yaml.safe_dump(alerts["spec"]))
        subprocess.run(["promtool", "check", "rules", rules], check=True)
    for plural in ("prometheuses", "servicemonitors", "prometheusrules", "alertmanagers"):
        crd = objects["CustomResourceDefinition", plural + ".monitoring.coreos.com"]
        write_schema(work, crd["spec"], "v1")


def check_dashboards(work, objects, dashboards):
    name = "monitoring-grafana"
    service = objects["Service", name]["spec"]
    if service["type"] != "ClusterIP" or service["ports"][0]["port"] != 80:
        raise SystemExit("Grafana requires an internal service on port 80")
    pod = objects["Deployment", name]["spec"]["template"]["spec"]
    grafana = next(c for c in pod["containers"] if c["name"] == "grafana")
    refs = {e["name"]: e["valueFrom"]["secretKeyRef"] for e in grafana["env"]
            if e["name"] in ("GF_SECURITY_ADMIN_USER", "GF_SECURITY_ADMIN_PASSWORD")}
    for key in ("user", "password"):
        if refs["GF_SECURITY_ADMIN_" + key.upper()] != {
                "name": "sre-grafana-admin", "key": "admin-" + key}:
            raise SystemExit("Grafana must use the deployment-managed admin Secret")

    config = objects["ConfigMap", name]["data"]
    source, = yaml.safe_load(config["datasources.yaml"])["datasources"]
    if source["type"] != "prometheus" or source["url"] != "http://monitoring-prometheus:9090":
        raise SystemExit("Grafana must query the cluster Prometheus service")
    provider, = yaml.safe_load(config["dashboardproviders.yaml"])["providers"]
    mount = next(m for m in grafana["volumeMounts"] if m["mountPath"] == provider["options"]["path"])
    volume = next(v for v in pod["volumes"] if v["name"] == mount["name"])
    boards = yaml.safe_load(dashboards.read_text())
    if (boards["kind"] != "ConfigMap" or boards["metadata"]["namespace"] != "monitoring"
            or boards["metadata"]["name"] != volume["configMap"]["name"]):
        raise SystemExit("Grafana must mount the dashboard ConfigMap")

    paths = sorted(Path("dashboards").glob("*.json"))
    if set(boards["data"]) != {path.name for path in paths}:
        raise SystemExit("Dashboard ConfigMap must match the JSON files in dashboards/")
    queries = []
    for path in paths:
        board = json.loads(boards["data"][path.name])
        expected = path.read_text().replace("${DS_PROMETHEUS}", source["uid"])
        if board != json.loads(expected):
            raise SystemExit(f"Incorrectly provisioned dashboard: {path}")
        if board["uid"] != "sre-" + path.stem or not board["panels"]:
            raise SystemExit(f"Invalid dashboard: {path}")
        for panel in board["panels"]:
            for item in [panel, *panel["targets"]]:
                if item["datasource"]["uid"] != source["uid"]:
                    raise SystemExit(f"Unknown data source in {path}")
            for target in panel["targets"]:
                queries.append({"record": f"panel_{len(queries)}", "expr": target["expr"]})
    if not queries:
        raise SystemExit("No dashboard queries")
    rules = work / "dashboard-queries.yaml"
    rules.write_text(yaml.safe_dump({"groups": [{"name": "dashboards", "rules": queries}]}))
    subprocess.run(["promtool", "check", "rules", rules], check=True)


def write_schema(work, spec, version):
    schema = next(v["schema"]["openAPIV3Schema"] for v in spec["versions"]
                  if v["name"] == version and v["served"])
    (work / (spec["names"]["kind"].lower() + ".json")).write_text(json.dumps(schema))


def validate(work):
    argocd = DEPLOYMENTS / "argocd"
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    root = work / "root.yaml"
    root.write_text((argocd / "root.yaml").read_text().replace("__REVISION__", revision))
    source = yaml.safe_load(root.read_text())["spec"]["source"]
    children = work / "children.yaml"
    parameter, = source["helm"]["parameters"]
    render(source["path"], "sre", children, "--set-string",
           f'{parameter["name"]}={parameter["value"]}')
    apps = {app["metadata"]["name"]: app["spec"]
            for app in yaml.safe_load_all(children.read_text())}
    for name in ("policies", "observability", "sample"):
        child = apps[name]["source"]
        if child["path"] != name or child["targetRevision"] != revision:
            raise SystemExit(f"{name} must deploy its own directory at the reviewed revision")
    hubble = apps["hubble-ui"]["source"]
    if hubble["path"] != "platform/hubble-ui" or hubble["targetRevision"] != revision:
        raise SystemExit("hubble-ui must deploy platform/hubble-ui at the reviewed revision")
    if source["targetRevision"] != revision:
        raise SystemExit("Every Git source must pin the same revision")
    argo = upstream(work, "argo-cd", "https://argoproj.github.io/argo-helm",
                    (argocd / "chart-version").read_text().strip(),
                    "argocd", argocd / "values.yaml")
    manifests = {}
    for name in ("kyverno", "monitoring"):
        chart, values = apps[name]["sources"]
        if values["targetRevision"] != revision:
            raise SystemExit(f"{name} values must pin the dispatched revision")
        path = chart["helm"]["valueFiles"][0].removeprefix(f'${values["ref"]}/')
        manifests[name] = upstream(work, chart["chart"], chart["repoURL"],
                                   chart["targetRevision"], name, path)
    dns = DEPLOYMENTS / "external-dns"
    manifests["external-dns"] = upstream(
        work, "external-dns", "https://kubernetes-sigs.github.io/external-dns/",
        (dns / "chart-version").read_text().strip(), "external-dns", dns / "values.yaml")
    deployment, = (obj for obj in yaml.safe_load_all(manifests["external-dns"].read_text())
                   if obj and obj["kind"] == "Deployment")
    pod = deployment["spec"]["template"]["spec"]
    args = pod["containers"][0]["args"]
    if (pod["serviceAccountName"] != "external-dns"
            or not {"--dry-run", "--source=gateway-httproute", "--provider=google"} <= set(args)):
        raise SystemExit("ExternalDNS must preview HTTPRoute records using Cloud DNS")

    headlamp = DEPLOYMENTS / "headlamp"
    manifests["headlamp"] = upstream(
        work, "headlamp", "https://kubernetes-sigs.github.io/headlamp/",
        (headlamp / "chart-version").read_text().strip(), "headlamp", headlamp / "values.yaml")
    check_headlamp(manifests["headlamp"])
    check_kyverno(work, manifests["kyverno"])
    dashboard_source = apps["monitoring"]["sources"][1]
    if dashboard_source.get("path") != "dashboards":
        raise SystemExit("Monitoring must deploy the dashboard chart")
    manifests["dashboards"] = work / "dashboards.yaml"
    render(dashboard_source["path"], "monitoring", manifests["dashboards"])
    check_monitoring(work, manifests["monitoring"], manifests["dashboards"])
    server = Path("sample/server.yaml").read_bytes()
    compile(yaml.safe_load(server)["data"]["server.py"], "server.py", "exec")
    deployment = yaml.safe_load(Path("sample/deployment.yaml").read_text())
    template = deployment["spec"]["template"]
    if template["metadata"]["annotations"]["checksum/server"] != hashlib.sha256(server).hexdigest():
        raise SystemExit("Refresh checksum/server with the SHA256 of sample/server.yaml")
    cron = yaml.safe_load(Path("sample/synthetic.yaml").read_text())
    probe = cron["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"][0]
    compile(probe["command"][-1], "synthetic.py", "exec")
    if probe["image"] != template["spec"]["containers"][0]["image"]:
        raise SystemExit("The synthetic probe must use the reviewed sample Python image")
    if (apps["sample"].get("ignoreDifferences") != [{
            "group": "apps", "kind": "Deployment", "namespace": "default",
            "name": "sample", "jsonPointers": ["/spec/replicas"]}]
            or "RespectIgnoreDifferences=true" not in apps["sample"]["syncPolicy"]["syncOptions"]):
        raise SystemExit("Leave only the sample replica count under HPA control")

    # The default registry omits CRDs and custom resources.
    url = (f"https://raw.githubusercontent.com/kubernetes/kubernetes/v{KUBERNETES}"
           "/api/openapi-spec/v3/apis__apiextensions.k8s.io__v1_openapi.json")
    api = json.loads(subprocess.check_output(["curl", "-fsSL", "--retry", "3", url]))
    crd = next(name for name in api["components"]["schemas"]
               if name.endswith(".CustomResourceDefinition"))
    # kubeconform lowercases ResourceKind, including on case-sensitive runners.
    (work / "customresourcedefinition.json").write_text(json.dumps({
        "$ref": f"#/components/schemas/{crd}", "components": api["components"],
    }))
    for obj in yaml.safe_load_all(argo.read_text()):
        if obj and obj["kind"] == "CustomResourceDefinition":
            write_schema(work, obj["spec"], "v1alpha1")

    subprocess.run(["kubeconform", "-strict", "-summary", "-kubernetes-version",
                    KUBERNETES, "-schema-location", str(work / "{{.ResourceKind}}.json"),
                    "-schema-location", "default", argo, *manifests.values(), "policies", "observability",
                    "sample", DEPLOYMENTS / "hubble-ui" / "ui.yaml",
                    argocd / "projects.yaml", root, children], check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Keep rendered manifests for inspection")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        validate(work)
        if args.output:
            args.output.mkdir(parents=True, exist_ok=True)
            for name in ("root", "children", "argocd", "kyverno", "monitoring",
                         "dashboards", "external-dns", "headlamp"):
                manifest = work / f"{name}.yaml"
                (args.output / manifest.name).write_bytes(manifest.read_bytes())
