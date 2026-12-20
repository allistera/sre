# /// script
# dependencies = ["PyYAML==6.0.3"]
# ///
"""Lint and render the bootstrap charts, then check their Kubernetes schemas."""

import json
import subprocess
import tempfile
from pathlib import Path

import yaml

DEPLOYMENTS = Path("kubernetes-deployments")
KUBERNETES = "1.36.0"


def render(chart, release, output, *options):
    options = ["--kube-version", KUBERNETES, "--namespace", release, *options]
    subprocess.run(["helm", "lint", chart, *options], check=True)
    with output.open("w") as stream:
        subprocess.run(["helm", "template", release, chart, *options],
                       stdout=stream, check=True)


def upstream(work, chart, repo, version, release, values):
    subprocess.run(["helm", "pull", chart, "--repo", repo, "--version", version,
                    "--untar", "--untardir", work], check=True)
    output = work / f"{release}.yaml"
    render(work / chart, release, output, "--values", values)
    return output


def check_kyverno_probes(manifest):
    deployments = {
        obj["metadata"]["name"]: obj["spec"]["template"]["spec"]
        for obj in yaml.safe_load_all(manifest.read_text())
        if obj and obj["kind"] == "Deployment"
    }
    for name in ("kyverno-admission-controller", "kyverno-cleanup-controller"):
        pod = deployments[name]
        container = next(c for c in pod["containers"]
                         if any(p["name"] == "https" for p in c.get("ports", [])))
        ports = {p["name"]: p["containerPort"] for p in container["ports"]}
        for probe in ("startupProbe", "livenessProbe", "readinessProbe"):
            port = container[probe]["httpGet"]["port"]
            if ports.get(port, port) != ports["https"]:
                raise SystemExit(f"{name} {probe} targets {port}, expected HTTPS port {ports['https']}")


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
    chart, values = apps["kyverno"]["sources"]
    if any(src["targetRevision"] != revision
           for src in (source, values, apps["policies"]["source"])):
        raise SystemExit("Every Git source must pin the same revision")
    values_path = chart["helm"]["valueFiles"][0].removeprefix(f'${values["ref"]}/')
    argo = upstream(work, "argo-cd", "https://argoproj.github.io/argo-helm",
                    (argocd / "chart-version").read_text().strip(),
                    "argocd", argocd / "values.yaml")
    kyverno = upstream(work, chart["chart"], chart["repoURL"], chart["targetRevision"],
                       "kyverno", values_path)
    check_kyverno_probes(kyverno)

    # kubeconform's default registry omits CRDs and Argo-specific resources.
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
            spec = obj["spec"]
            schema = next(v["schema"]["openAPIV3Schema"] for v in spec["versions"]
                          if v["name"] == "v1alpha1")
            (work / (spec["names"]["kind"].lower() + ".json")).write_text(json.dumps(schema))

    subprocess.run(["kubeconform", "-strict", "-summary", "-kubernetes-version",
                    KUBERNETES, "-schema-location", str(work / "{{.ResourceKind}}.json"),
                    "-schema-location", "default", argo, kyverno,
                    argocd / "projects.yaml", root, children], check=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        validate(Path(directory))
