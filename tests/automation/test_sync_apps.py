import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sync_apps import deploy, ensure_grafana_admin


@patch("sync_apps.subprocess.run")
class ApplicationDeploymentTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.alerts = self.root / "observability"
        self.policies = self.root / "policies"
        self.alerts.mkdir()
        self.policies.mkdir()
        self.revision = "a" * 40

    def test_bootstrap_without_policies(self, run):
        (self.policies / "empty.yaml").write_text("---\n# placeholder\n")
        deploy(self.revision, self.policies, self.alerts)
        commands = [c.args[0] for c in run.call_args_list]
        root = run.call_args_list[1].kwargs["input"]
        self.assertEqual(root.count(self.revision), 2)
        self.assertNotIn("__REVISION__", root)
        self.assertEqual([cmd[2:4] for cmd in commands if cmd[0] == "argocd"], [
            ["sync", "sre"], ["wait", "sre"],
            ["sync", "kyverno"], ["wait", "kyverno"],
            ["sync", "monitoring"], ["wait", "monitoring"],
        ])
        self.assertIn("deployment/kyverno-admission-controller", commands[-10])
        self.assertEqual(commands[-9][:4], ["kubectl", "get", "namespace", "monitoring"])
        self.assertEqual(commands[-8][:4], ["kubectl", "get", "secret", "sre-grafana-admin"])
        self.assertIn("crd/prometheusrules.monitoring.coreos.com", commands[-5])
        self.assertIn("deployment/monitoring-operator", commands[-4])
        self.assertIn("deployment/monitoring-kube-state-metrics", commands[-3])
        self.assertIn("deployment/monitoring-grafana", commands[-2])
        self.assertIn("prometheus.monitoring.coreos.com/monitoring", commands[-1])

    @patch("sync_apps.secrets.token_urlsafe", return_value="test-only")
    def test_create_grafana_login_once(self, generate, run):
        run.return_value.stdout = b""
        ensure_grafana_admin()
        self.assertEqual(run.call_args_list[1].args[0], ["kubectl", "create", "namespace", "monitoring"])
        self.assertEqual(run.call_args.args[0], ["kubectl", "create", "-f", "-"])
        self.assertTrue(run.call_args.kwargs["capture_output"])
        secret = json.loads(run.call_args.kwargs["input"])
        self.assertEqual(secret["metadata"], {"namespace": "monitoring", "name": "sre-grafana-admin"})
        self.assertEqual(secret["stringData"], {"admin-user": "admin", "admin-password": "test-only"})
        run.reset_mock()
        run.return_value.stdout = b"present"
        ensure_grafana_admin()
        self.assertEqual([call.args[0][1] for call in run.call_args_list], ["get", "get"])
        generate.assert_called_once()

    def test_independent_preflights_and_sync_order(self, run):
        policy = self.policies / "nested folder" / "policy.yaml"
        alert = self.alerts / "alerts" / "alert.yaml"
        for path in (policy, alert, self.policies / "other.yml", self.alerts / "other.json"):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("kind: ConfigMap\n")
        self.policies.joinpath("empty.yaml").touch()
        deploy(self.revision, self.policies, self.alerts)
        commands = [c.args[0] for c in run.call_args_list]
        preflights = [cmd for cmd in commands if "--dry-run=server" in cmd]
        self.assertEqual(len(preflights), 2)
        for cmd, path, name in zip(preflights, (policy, alert), ("policies", "observability")):
            self.assertEqual(cmd, [
                "kubectl", "apply", "--server-side", "--dry-run=server",
                "--namespace=default", "--field-manager=argocd-controller", "-f", str(path),
            ])
            index = commands.index(cmd)
            self.assertEqual(commands[index + 1][:4], ["argocd", "app", "sync", name])
            self.assertEqual(commands[index + 2][:4], ["argocd", "app", "wait", name])
        first, second = map(commands.index, preflights)
        self.assertIn("deployment/kyverno-admission-controller", commands[first - 1])
        self.assertIn("--for=condition=Available", commands[second - 1])

    def test_failure_blocks_only_its_own_branch_and_fails_rollout(self, run):
        policy = self.policies / "policy.yaml"
        alert = self.alerts / "alert.yaml"
        policy.write_text("kind: ValidatingPolicy\n")
        alert.write_text("kind: PrometheusRule\n")
        for failure, blocked, other in [
            ("kyverno", "policies", "observability"),
            ("deployment/kyverno-admission-controller", "policies", "observability"),
            (str(policy), "policies", "observability"),
            ("sre-grafana-admin", "observability", "policies"),
            ("monitoring", "observability", "policies"),
            ("crd/prometheusrules.monitoring.coreos.com", "observability", "policies"),
            ("deployment/monitoring-operator", "observability", "policies"),
            ("deployment/monitoring-kube-state-metrics", "observability", "policies"),
            ("deployment/monitoring-grafana", "observability", "policies"),
            ("--for=condition=Available", "observability", "policies"),
            (str(alert), "observability", "policies"),
        ]:
            with self.subTest(failure=failure):
                def fail_at(command, **kwargs):
                    if failure in command and (failure != "monitoring" or command[0] == "argocd"):
                        raise subprocess.CalledProcessError(1, command)
                    return subprocess.CompletedProcess(command, 0, stdout=b"present")

                run.reset_mock()
                run.side_effect = fail_at
                with self.assertRaisesRegex(SystemExit, blocked):
                    deploy(self.revision, self.policies, self.alerts)
                synced = [c.args[0][3] for c in run.call_args_list
                          if c.args[0][:3] == ["argocd", "app", "sync"]]
                self.assertNotIn(blocked, synced)
                self.assertIn(other, synced)

    def test_root_failure_stops_both_branches(self, run):
        run.side_effect = subprocess.CalledProcessError(1, ["kubectl"])
        with self.assertRaises(subprocess.CalledProcessError):
            deploy(self.revision, self.policies, self.alerts)
        run.assert_called_once()

    def test_rejects_symlink_before_bootstrap(self, run):
        for directory in (self.policies, self.alerts):
            link = directory / "link.yaml"
            link.symlink_to("external.yaml")
            with self.assertRaises(SystemExit):
                deploy(self.revision, self.policies, self.alerts)
            run.assert_not_called()
            link.unlink()

    def test_rejects_moving_revision(self, run):
        with self.assertRaises(SystemExit):
            deploy("main", self.policies, self.alerts)
        run.assert_not_called()
