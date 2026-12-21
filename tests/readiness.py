# /// script
# dependencies = ["PyYAML==6.0.3"]
# ///
"""Exercise report gates and negative rollout paths without cluster access."""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path("scripts").resolve()))

from scorecard import WEIGHTS, report
from smoke import apps_ready, audit_probe, nodes_ready, reports_ok


class ReadinessTest(unittest.TestCase):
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

    def test_require_all_apps_and_nodes(self):
        self.assertFalse(nodes_ready([]))
        node = {"status": {"conditions": [{"type": "Ready", "status": "True"}]}}
        self.assertTrue(nodes_ready([node]))
        self.assertFalse(nodes_ready([node, {"status": {}}]))
        apps = [{"metadata": {"name": name}, "status": {
            "sync": {"status": "Synced"}, "health": {"status": "Healthy"}}}
            for name in ("sre", "sample", "policies", "kyverno", "monitoring", "observability")]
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
