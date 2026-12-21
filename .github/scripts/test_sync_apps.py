import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sync_apps import deploy


@patch("sync_apps.subprocess.run")
class ApplicationDeploymentTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.revision = "a" * 40

    def test_bootstrap_without_policies(self, run):
        (self.root / "empty.yaml").write_text("---\n# placeholder\n")
        deploy(self.revision, self.root)
        commands = [c.args[0] for c in run.call_args_list]
        root = run.call_args_list[1].kwargs["input"]
        self.assertEqual(root.count(self.revision), 2)
        self.assertNotIn("__REVISION__", root)
        self.assertEqual([cmd[2:4] for cmd in commands if cmd[0] == "argocd"], [
            ["sync", "sre"], ["wait", "sre"],
            ["sync", "kyverno"], ["wait", "kyverno"],
            ["sync", "monitoring"], ["wait", "monitoring"],
        ])
        self.assertIn("deployment/kyverno-admission-controller", commands[-7])
        self.assertIn("crd/prometheusrules.monitoring.coreos.com", commands[-4])
        self.assertIn("deployment/monitoring-operator", commands[-3])
        self.assertIn("deployment/monitoring-kube-state-metrics", commands[-2])
        self.assertIn("prometheus.monitoring.coreos.com/monitoring", commands[-1])

    def test_all_policies_dry_run_before_sync(self, run):
        policy = self.root / "resources" / "nested folder" / "policy.yaml"
        alert = self.root / "monitoring" / "alert.yaml"
        for path in (policy, alert, self.root / "other.yml", self.root / "other.json"):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("kind: ConfigMap\n")
        (self.root / "empty.yaml").touch()
        deploy(self.revision, self.root)
        commands = [c.args[0] for c in run.call_args_list]
        self.assertIn("--for=condition=Available", commands[-4])
        self.assertEqual(commands[-3], [
            "kubectl", "apply", "--server-side", "--dry-run=server",
            "--namespace=default", "--field-manager=argocd-controller",
            "-f", str(alert), "-f", str(policy),
        ])
        self.assertEqual(commands[-2][:4], ["argocd", "app", "sync", "policies"])
        self.assertEqual(commands[-1][:4], ["argocd", "app", "wait", "policies"])

    def test_failed_readiness_or_dry_run_stops_policy_sync(self, run):
        (self.root / "rule.yaml").write_text("kind: ClusterPolicy\n")
        for failure in ("kyverno", "rollout", "monitoring",
                        "crd/prometheusrules.monitoring.coreos.com",
                        "deployment/monitoring-operator",
                        "deployment/monitoring-kube-state-metrics",
                        "--for=condition=Available", "--dry-run=server"):
            with self.subTest(failure=failure):
                def fail_at(command, **kwargs):
                    if failure in command:
                        raise subprocess.CalledProcessError(1, command)

                run.reset_mock()
                run.side_effect = fail_at
                with self.assertRaises(subprocess.CalledProcessError):
                    deploy(self.revision, self.root)
                self.assertIn(failure, run.call_args.args[0])
                self.assertFalse(any("policies" in c.args[0] for c in run.call_args_list))

    def test_rejects_symlink_before_bootstrap(self, run):
        (self.root / "link.yaml").symlink_to("external.yaml")
        with self.assertRaises(SystemExit):
            deploy(self.revision, self.root)
        run.assert_not_called()

    def test_rejects_moving_revision(self, run):
        with self.assertRaises(SystemExit):
            deploy("main", self.root)
        run.assert_not_called()
