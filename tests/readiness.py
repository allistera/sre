# /// script
# dependencies = ["PyYAML==6.0.3"]
# ///
"""Exercise report gates and negative rollout paths without cluster access."""

import json
import sys
import unittest
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch

sys.path.insert(0, str(Path("scripts").resolve()))

from scorecard import WEIGHTS, read_results, report
from smoke import apps_ready, audit_probe, nodes_ready, reports_ok


class ReadinessTest(unittest.TestCase):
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
        fixture = [{"kind": "Deployment", "metadata": {"name": "api", "labels": {
            "owner": "platform", "app.kubernetes.io/name": "fixture"}}}]
        findings = {("Deployment", "api"): {p: p != "governance" for p in policies}}
        args = (fixture, policies, findings)
        text, failed = report(*args, 90, set())
        self.assertFalse(failed)
        self.assertIn("90.0/100", text)
        self.assertIn("platform / fixture", text)
        self.assertIn("fix", text)
        self.assertTrue(report(*args, 91, set())[1])
        self.assertTrue(report(*args, 80, {"governance"})[1])
        with self.assertRaises(SystemExit):
            report(*args, 80, {"typo"})
        findings["Deployment", "api"].pop("resources")
        with self.assertRaises(SystemExit):
            report(*args, 80, set())

    def test_require_all_apps_and_nodes(self):
        self.assertFalse(nodes_ready([]))
        node = {"status": {"conditions": [{"type": "Ready", "status": "True"}]}}
        self.assertTrue(nodes_ready([node]))
        self.assertFalse(nodes_ready([node, {"status": {}}]))
        apps = [{"metadata": {"name": name}, "status": {
            "sync": {"status": "Synced"}, "health": {"status": "Healthy"}}}
            for name in ("sre", "policies", "kyverno", "monitoring", "observability")]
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
        kubectl.return_value = '{"metadata":{"uid":"probe"}}'
        with self.assertRaises(SystemExit), audit_probe():
            self.fail("Failed policy checks must block rollout")
        calls = kubectl.call_args_list
        created = [json.loads(c.kwargs["data"]) for c in calls if "create" in c.args]
        self.assertEqual([o["kind"] for o in created], [
            "PodDisruptionBudget", "NetworkPolicy", "Deployment", "Deployment"])
        self.assertEqual([o["spec"]["replicas"] for o in created[2:]], [2, 0])
        self.assertTrue(all(o["spec"]["paused"] for o in created[2:]))
        self.assertEqual([c.args[3] for c in calls if "delete" in c.args],
                         [o["kind"].lower() + "/" + o["metadata"]["name"]
                          for o in reversed(created)])


if __name__ == "__main__":
    unittest.main()
