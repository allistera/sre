# /// script
# dependencies = ["PyYAML==6.0.3"]
# ///
"""Exercise report gates and negative rollout paths without cluster access."""

import json
import re
import socket
import sys
import unittest
from http.client import HTTPConnection
from pathlib import Path
from subprocess import CompletedProcess
from threading import Thread
from unittest.mock import patch

import yaml

sys.path.insert(0, str(Path("scripts").resolve()))

from scorecard import WEIGHTS, read_results, report
from smoke import apps_ready, audit_probe, nodes_ready, reports_ok, scaling_ready


class SampleServerTest(unittest.TestCase):
    def setUp(self):
        config = yaml.safe_load(Path("sample/server.yaml").read_text())
        namespace = {"__name__": "sample"}
        exec(compile(config["data"]["server.py"], "server.py", "exec"), namespace)
        self.handler = namespace["Handler"]
        self.counts = namespace["counts"]
        self.server = namespace["ThreadingHTTPServer"]

    def test_disconnects_preserve_application_error_counts(self):
        for path in ("/live", "/metrics", "/", "/synthetic"):
            client, peer = socket.socketpair()
            with peer:
                with client:
                    client.sendall(f"GET {path} HTTP/1.0\r\n\r\n".encode())
                self.handler(peer, ("localhost", 0), None)
        self.assertEqual(self.counts["disconnects"], 4)
        self.assertEqual(self.counts["requests"], 2)
        self.assertEqual(self.counts["errors"], 2)
        self.assertEqual(self.counts["external"], 1)

    def test_incomplete_request_does_not_block_probes(self):
        with self.server(("127.0.0.1", 0), self.handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with socket.create_connection(server.server_address) as slow:
                    slow.sendall(b"GET / HTTP/1.0\r\n")
                    for path, expected in (("/live", b"ok"), ("/synthetic", b"sample ready\n")):
                        conn = HTTPConnection(*server.server_address, timeout=2)
                        try:
                            conn.request("GET", path)
                            self.assertEqual(conn.getresponse().read(), expected)
                        finally:
                            conn.close()
            finally:
                server.shutdown()
                thread.join()


class ReadinessTest(unittest.TestCase):
    def test_apply_phase_order(self):
        workflow = yaml.safe_load(Path(".github/workflows/kubernetes-deployment.yml").read_text())
        job = workflow["jobs"]["deploy-apps"]
        self.assertEqual(job["needs"], "apply-cluster")
        self.assertEqual(job["environment"], "kubernetes-deployer")
        steps = [step for step in job["steps"] if " — " in step.get("name", "")]
        self.assertEqual([step["name"].split()[0] for step in steps], list("12234556"))
        for step, required in zip(steps, [
                "daemonset/anetd", "helm upgrade --install argocd", "sync_apps.py automation",
                "sync_apps.py security", "helm upgrade --install external-dns",
                "sync_apps.py observability", "helm upgrade --install headlamp headlamp",
                "sync_apps.py reliability"], strict=True):
            self.assertIn(required, step["run"])
            self.assertNotIn("continue-on-error", step)
            self.assertNotIn("if", step)
        self.assertIn("secrets-store-gke.csi.k8s.io", steps[3]["run"])
        self.assertIn("service/opentelemetry-collector", steps[5]["run"])
        self.assertEqual(steps[6]["working-directory"], "platform/headlamp")
        self.assertIn('--version "$(cat chart-version)" --values values.yaml', steps[6]["run"])
        self.assertIn("--namespace headlamp --create-namespace --wait", steps[6]["run"])

    def test_active_scaling_and_disruption_headroom(self):
        active = {"status": {"conditions": [{"type": "ScalingActive", "status": "True"}]}}
        budget = {"status": {"currentHealthy": 2, "disruptionsAllowed": 1}}
        self.assertTrue(scaling_ready(active, budget))
        self.assertFalse(scaling_ready({}, budget))
        budget["status"]["disruptionsAllowed"] = 0
        self.assertFalse(scaling_ready(active, budget))

    @patch("http.client.HTTPConnection")
    def test_service_probe_checks_status_and_body(self, connection):
        cron = yaml.safe_load(Path("sample/synthetic.yaml").read_text())
        pod = cron["spec"]["jobTemplate"]["spec"]["template"]["spec"]
        code = pod["containers"][0]["command"][-1]
        response = connection.return_value.getresponse.return_value
        response.status = 200
        response.read.return_value = b"sample ready\n"
        exec(code, {})
        connection.assert_called_once_with("sample", 8080, timeout=5)
        connection.return_value.request.assert_called_once_with("GET", "/synthetic")
        response.status = 500
        with self.assertRaises(SystemExit):
            exec(code, {})
        response.status = 200
        response.read.return_value = b"wrong response"
        with self.assertRaises(SystemExit):
            exec(code, {})

    def test_same_name_in_two_kinds(self):
        check = ("Deployment", "api", "require-minimum-replicas")
        excluded = {"RESOURCE": "v1/Service/default/api", "POLICY": check[2],
                    "RESULT": "Pass", "REASON": "Excluded", "RULE": ""}
        evaluated = dict(excluded, RESOURCE="apps/v1/Deployment/default/api",
                         REASON="Ok", RULE="validation")
        autogen = dict(excluded, RESOURCE=evaluated["RESOURCE"])
        result = CompletedProcess([], 0, json.dumps([excluded, autogen, evaluated], indent=2))
        self.assertTrue(read_results(result, {check})[check[:2]][check[2]])
        with self.assertRaises(SystemExit):
            read_results(CompletedProcess([], 0, json.dumps([autogen], indent=2)), {check})
        with self.assertRaises(SystemExit):
            read_results(result, {("Service", "api", check[2])})
        evaluated.update(RESULT="Fail", REASON="Want pass, got fail")
        failure = CompletedProcess([], 1, json.dumps([excluded, evaluated], indent=2))
        self.assertFalse(read_results(failure, {check})[check[:2]][check[2]])

    def test_threshold_and_critical_override(self):
        policies = {k: (Path("policies", k, k + ".yaml"),
                        {"validations": [{"message": "fix"}]}) for k in WEIGHTS}
        sample = [{"kind": "Deployment", "metadata": {"name": "api", "labels": {
            "owner": "platform", "app.kubernetes.io/name": "sample"}}}]
        findings = {("Deployment", "api"): {p: p != "governance" for p in policies}}
        args = (sample, policies, findings)
        text, failed = report(*args, 90, set())
        self.assertFalse(failed)
        self.assertIn("90.0/100", text)
        self.assertIn("platform / sample", text)
        self.assertIn("fix", text)
        self.assertTrue(report(*args, 91, set())[1])
        self.assertTrue(report(*args, 80, {"governance"})[1])
        with self.assertRaises(SystemExit):
            report(*args, 80, {"typo"})
        findings["Deployment", "api"].pop("resources")
        with self.assertRaises(SystemExit):
            report(*args, 80, set())

    def test_scorecard_matches_workload_readiness_rules(self):
        rules = yaml.safe_load(Path("observability/alerts/workload-readiness.yaml").read_text())
        entries = rules["spec"]["groups"][0]["rules"]
        categories = {}
        weights = {}
        for entry in entries:
            if entry.get("record") != "sre:readiness_points":
                continue
            category = entry["labels"]["category"]
            match = re.search(r'policy=~"([^"]+)"}\s*\)\s*\*\s*(\d+)', entry["expr"])
            self.assertIsNotNone(match, f"Could not parse readiness rule for {category}")
            categories[category] = set(match.group(1).split("|"))
            weights[category] = int(match.group(2))
        self.assertEqual(weights, WEIGHTS)
        for category in WEIGHTS:
            expected = {
                yaml.safe_load(path.read_text())["metadata"]["name"]
                for path in Path("policies", category).glob("*.yaml")
                if yaml.safe_load(path.read_text())["kind"] == "ValidatingPolicy"
                and any(r["resources"] and any(
                    k in ("deployments", "statefulsets", "pods") for k in r["resources"]
                ) for r in yaml.safe_load(path.read_text())["spec"]["matchConstraints"]["resourceRules"])
                and yaml.safe_load(path.read_text())["metadata"]["name"]
                not in {"require-ingress-tls", "restrict-service-exposure",
                        "validate-hpa", "validate-pdb", "validate-resource-quota"}
            }
            self.assertEqual(categories[category], expected, f"Drift in {category} policies")

    def test_worker_hours_matches_scrape_interval(self):
        values = yaml.safe_load(Path("platform/prometheus/values.yaml").read_text())
        interval = values["prometheus"]["prometheusSpec"]["scrapeInterval"]
        self.assertTrue(interval.endswith("s"), interval)
        seconds = int(interval[:-1])
        rules = yaml.safe_load(Path("observability/alerts/resource-usage.yaml").read_text())
        worker_rule = next(
            r for r in rules["spec"]["groups"][0]["rules"]
            if r.get("record") == "sre:worker_hours:30d"
        )
        match = re.search(r"/\s*(\d+)\s*$", worker_rule["expr"].strip())
        self.assertIsNotNone(match)
        self.assertEqual(int(match.group(1)), 3600 // seconds)

    def test_require_all_apps_and_nodes(self):
        self.assertFalse(nodes_ready([]))
        node = {"status": {"conditions": [{"type": "Ready", "status": "True"}]}}
        self.assertTrue(nodes_ready([node]))
        self.assertFalse(nodes_ready([node, {"status": {}}]))
        apps = [{"metadata": {"name": name}, "status": {
            "sync": {"status": "Synced"}, "health": {"status": "Healthy"}}}
            for name in ("sre", "sample", "policies", "kyverno", "monitoring", "observability", "hubble-ui")]
        self.assertTrue(apps_ready(apps))
        self.assertFalse(apps_ready(apps[:-1]))
        apps[0]["status"]["health"]["status"] = "Degraded"
        self.assertFalse(apps_ready(apps))

    def test_match_reports_by_uid(self):
        reports = [{"scope": {"uid": uid}, "results": [
            {"policy": "require-minimum-replicas", "result": result}]}
            for uid, result in [("live", "pass"), ("probe", "fail")]]
        self.assertTrue(reports_ok(reports, "probe", "live"))
        self.assertFalse(reports_ok(reports, "old", "live"))
        reports[0]["results"].append({"policy": "test", "result": "error"})
        self.assertFalse(reports_ok(reports, "probe", "live"))

    @patch("smoke.verify", side_effect=SystemExit)
    @patch("smoke.kubectl")
    def test_probe_cleanup_on_failure(self, kubectl, verify):
        kubectl.side_effect = ['{"metadata":{"uid":"live"}}', '{"metadata":{"uid":"probe"}}', ""]
        with self.assertRaises(SystemExit):
            audit_probe()
        self.assertIn('"replicas": 0', kubectl.call_args_list[1].kwargs["data"])
        self.assertIn("delete", kubectl.call_args.args)


if __name__ == "__main__":
    unittest.main()
