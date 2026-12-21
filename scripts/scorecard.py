# /// script
# dependencies = ["PyYAML==6.0.3"]
# ///
"""Evaluate the checked-in sample manifests with the pinned offline Kyverno CLI."""

import json
import os
import re
import subprocess
import tempfile
from collections import defaultdict
from pathlib import Path

import yaml

WEIGHTS = {"reliability": 30, "resources": 20, "security": 20,
           "supply-chain": 10, "networking": 10, "governance": 10}
DEFAULT_CRITICAL = "disallow-privileged,require-non-root,restrict-host-namespaces"
CONTROLLERS = {"Deployment", "StatefulSet"}


def evaluate(policies, resources):
    namespace = {"apiVersion": "v1", "kind": "Namespace", "metadata": {
        "name": "default", "labels": {"kubernetes.io/metadata.name": "default"}}}
    # Kyverno seeds the fake cluster with every resource under test.
    # Repeating a budget or network policy in clusterResources panics the CLI.
    context = {"apiVersion": "cli.kyverno.io/v1alpha1", "kind": "ClusterResource",
               "metadata": {"name": "context"}, "spec": {"resources": [namespace]}}
    test = {"apiVersion": "cli.kyverno.io/v1alpha1", "kind": "Test",
            "metadata": {"name": "scorecard"}, "clusterResources": ["context.yaml"],
            "policies": ["policies.yaml"], "resources": ["resources.yaml"], "results": []}
    expected = set()
    for obj in resources:
        kind, name = obj["kind"], obj["metadata"]["name"]
        if obj["metadata"].get("namespace") != "default":
            raise SystemExit("Scorecard requires explicit default namespace")
        plural = "ingresses" if kind == "Ingress" else kind.lower() + "s"
        for policy, (_, spec) in policies.items():
            matches = spec["matchConstraints"]["resourceRules"][0]["resources"]
            if plural in matches or (kind in CONTROLLERS and "pods" in matches):
                test["results"].append({"policy": policy, "kind": kind, "resources": [name],
                                        "isValidatingPolicy": True, "result": "pass"})
                expected.add((kind, name, policy))
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        (root / "kyverno-test.yaml").write_text(yaml.safe_dump(test))
        (root / "context.yaml").write_text(yaml.safe_dump(context))
        (root / "resources.yaml").write_text(yaml.safe_dump_all(resources))
        (root / "policies.yaml").write_text(yaml.safe_dump_all(
            yaml.safe_load(p.read_text()) for p, _ in policies.values()))
        result = subprocess.run(["kyverno", "test", folder, "--require-tests", "-o", "json"],
                                text=True, capture_output=True, timeout=120)
    # CLI emits progress and summary lines around its JSON table.
    table = re.search(r"^\[\s*\{.*?^\]", result.stdout, re.M | re.S)
    if not table:
        raise SystemExit(f"No machine-readable Kyverno results (exit {result.returncode})")
    findings = defaultdict(dict)
    failures = 0
    for row in json.loads(table[0]):
        kind, _, name = row["RESOURCE"].split("/")[-3:]
        policy = row["POLICY"]
        if (kind, name, policy) not in expected:
            raise SystemExit("Unexpected Kyverno result")
        expected.remove((kind, name, policy))
        passed = row["RESULT"] == "Pass" and row["REASON"] == "Ok"
        if not passed and row["REASON"] != "Want pass, got fail":
            raise SystemExit(f"Missing or invalid evaluation of {policy} for {kind}/{name}")
        failures += not passed
        findings[kind, name][policy] = passed
    if expected or result.returncode != int(failures > 0):
        raise SystemExit("Incomplete Kyverno results")
    return findings


def score(checks, categories):
    groups = defaultdict(list)
    for policy, passed in checks.items():
        groups[categories[policy]].append(passed)
    if groups.keys() != WEIGHTS.keys():
        raise SystemExit("Missing readiness category")
    return sum(weight * sum(groups[group]) / len(groups[group])
               for group, weight in WEIGHTS.items())


def report(resources, policies, findings, minimum, critical):
    categories = {name: path.parent.name for name, (path, _) in policies.items()}
    if not 0 <= minimum <= 100 or critical - policies.keys():
        raise SystemExit("Invalid minimum score or unknown critical policies")
    lines = [f"### Workload readiness (minimum {minimum}/100)", ""]
    failed = False
    count = 0
    for obj in resources:
        kind, meta = obj["kind"], obj["metadata"]
        name = meta["name"]
        checks = findings.get((kind, name), {})
        violations = {p for p, ok in checks.items() if not ok}
        if kind in CONTROLLERS:
            count += 1
            value = score(checks, categories)
            failed |= value < minimum or bool(critical & violations)
            labels = meta.get("labels", {})
            lines.append(f"#### {labels.get('owner', 'unowned')} / "
                         f"{labels.get('app.kubernetes.io/name', 'unknown')} "
                         f"({kind}/{name}) — {value:.1f}/100")
            lines.append(f"{len(checks) - len(violations)} of {len(checks)} policies passed.")
        elif violations:
            failed = True
            lines.append(f"#### {kind}/{name} — supporting resource failed")
        for policy in sorted(violations):
            path, spec = policies[policy]
            url = "https://github.com/allistera/sre/blob/" + os.getenv("GITHUB_SHA", "main")
            message = spec["validations"][0]["message"]
            flag = " (critical)" if policy in critical else ""
            lines.append(f"- [{policy}]({url}/{path}){flag} — {message}")
        lines.append("")
    if not count:
        raise SystemExit("No application controllers to score")
    return "\n".join(lines), failed


def main():
    policies = {}
    for path in sorted(Path("policies").rglob("*.yaml")):
        obj = yaml.safe_load(path.read_text())
        if obj["kind"] == "ValidatingPolicy":
            policies[obj["metadata"]["name"]] = (path, obj["spec"])
    resources = [o for p in sorted(Path("sample").rglob("*.yaml"))
                 for o in yaml.safe_load_all(p.read_text()) if o]
    minimum = int(os.getenv("READINESS_MINIMUM") or 85)
    critical = {s.strip() for s in (os.getenv("CRITICAL_POLICIES") or DEFAULT_CRITICAL).split(",")}
    summary, failed = report(resources, policies, evaluate(policies, resources), minimum, critical)
    print(summary)
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as output:
            print(summary, file=output)
    if failed:
        raise SystemExit("Readiness gate failed")


if __name__ == "__main__":
    main()
