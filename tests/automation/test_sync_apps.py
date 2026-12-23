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
        self.sample = self.root / "sample"
        self.sample.mkdir()
        self.network = self.sample / "network-policies.yaml"
        self.network.write_text("kind: NetworkPolicy")
        (self.sample / "deployment.yaml").write_text("kind: Deployment")

    def rollout(self):
        for phase in ("automation", "security", "observability", "reliability"):
            deploy(phase, self.revision, self.policies, self.alerts, self.sample)

    def test_bootstrap_without_policies(self, run):
        run.return_value.stdout = ""
        (self.policies / "empty.yaml").write_text("---\n# placeholder\n")
        self.rollout()
        commands = [c.args[0] for c in run.call_args_list]
        root = run.call_args_list[1].kwargs["input"]
        self.assertEqual(root.count(self.revision), 2)
        self.assertNotIn("__REVISION__", root)
        self.assertEqual([cmd[2:4] for cmd in commands if cmd[0] == "argocd"], [
            ["sync", "sre"], ["wait", "sre"],
            ["sync", "kyverno"], ["wait", "kyverno"],
            ["sync", "sample"],  # network policies only
            ["sync", "hubble-ui"], ["wait", "hubble-ui"],
            ["sync", "monitoring"], ["wait", "monitoring"],
            ["sync", "sample"], ["wait", "sample"],
        ])
        for required in ("deployment/kyverno-admission-controller",
                         "crd/prometheusrules.monitoring.coreos.com",
                         "deployment/monitoring-operator", "deployment/monitoring-kube-state-metrics",
                         "deployment/monitoring-grafana", "prometheus.monitoring.coreos.com/monitoring"):
            self.assertTrue(any(required in cmd for cmd in commands), required)

    def test_hubble_ui_waits_for_managed_relay(self, run):
        deploy("observability", self.revision, self.policies, self.alerts, self.sample)
        kubectl = ["kubectl", "-n", "gke-managed-dpv2-observability"]
        self.assertEqual([call.args[0] for call in run.call_args_list[:5]], [
            [*kubectl, "wait", "--for=create", "deployment/hubble-relay", "--timeout=10m"],
            [*kubectl, "rollout", "status", "deployment/hubble-relay", "--timeout=5m"],
            ["argocd", "app", "sync", "hubble-ui", "--core", "--timeout", "600"],
            ["argocd", "app", "wait", "hubble-ui", "--core", "--sync", "--health", "--operation", "--timeout", "600"],
            [*kubectl, "rollout", "status", "deployment/hubble-ui", "--timeout=5m"],
        ])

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

    def test_phased_preflights_and_sync_order(self, run):
        run.return_value.stdout = ""
        policy = self.policies / "nested folder" / "policy.yaml"
        alert = self.alerts / "alerts" / "alert.yaml"
        for path in (policy, alert, self.policies / "other.yml", self.alerts / "other.json"):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("kind: ConfigMap\n")
        self.policies.joinpath("empty.yaml").touch()
        self.rollout()
        commands = [c.args[0] for c in run.call_args_list]
        preflights = [cmd for cmd in commands if "--dry-run=server" in cmd]
        self.assertEqual(len(preflights), 5)
        for cmd, path, name in zip(preflights, (policy, self.network, alert), ("policies", "sample", "observability"), strict=False):
            self.assertEqual(cmd, [
                "kubectl", "apply", "--server-side", "--dry-run=server",
                "--namespace=default", "--field-manager=argocd-controller", "-f", str(path),
            ])
            self.assertEqual(commands[commands.index(cmd) + 1][:4], ["argocd", "app", "sync", name])
        self.assertIn("deployment/kyverno-admission-controller", commands[commands.index(preflights[0]) - 1])
        self.assertIn("--for=condition=Available", commands[commands.index(preflights[2]) - 1])
        syncs = [cmd for cmd in commands if cmd[:3] == ["argocd", "app", "sync"]]
        self.assertEqual([c[3] for c in syncs], [
            "sre", "kyverno", "policies", "sample", "hubble-ui", "monitoring", "observability", "sample", "observability"])
        self.assertEqual(syncs[3][-2:], ["--resource", "networking.k8s.io:NetworkPolicy:*"])
        self.assertEqual(syncs[6][-2:], ["--resource", "!monitoring.coreos.com:PrometheusRule:sample-slos"])
        self.assertNotIn("--resource", syncs[7])
        self.assertNotIn("--resource", syncs[8])
        self.assertIn(str(self.sample / "deployment.yaml"), preflights[3])

    def test_preflight_preserves_scaled_replicas(self, run):
        run.return_value.stdout = "4"
        deploy("reliability", self.revision, self.policies, self.alerts, self.sample)
        commands = [c.args[0] for c in run.call_args_list]
        self.assertIn("--local", commands[1])
        self.assertIn(json.dumps({"spec": {"replicas": 4}}), commands[1])
        self.assertIn("--dry-run=server", commands[2])
        self.assertIn("-", commands[2])
        self.assertNotIn(str(self.sample / "deployment.yaml"), commands[2])

    def test_failure_stops_later_phases(self, run):
        policy = self.policies / "policy.yaml"
        alert = self.alerts / "alert.yaml"
        policy.write_text("kind: ValidatingPolicy\n")
        alert.write_text("kind: PrometheusRule\n")
        for failure, blocked in [
            ("kyverno", "policies"), ("deployment/kyverno-admission-controller", "policies"),
            (str(policy), "policies"), (str(self.network), "monitoring"),
            ("deployment/hubble-relay", "monitoring"), ("deployment/hubble-ui", "monitoring"),
            ("sre-grafana-admin", "observability"), ("monitoring", "observability"),
            ("crd/prometheusrules.monitoring.coreos.com", "observability"),
            ("deployment/monitoring-operator", "observability"),
            ("deployment/monitoring-kube-state-metrics", "observability"),
            ("deployment/monitoring-grafana", "observability"),
            ("--for=condition=Available", "observability"), (str(alert), "observability"),
        ]:
            with self.subTest(failure=failure):
                def fail_at(command, failure=failure, **kwargs):
                    if failure in command and (failure != "monitoring" or command[0] == "argocd"):
                        raise subprocess.CalledProcessError(1, command)
                    return subprocess.CompletedProcess(command, 0, stdout="present")

                run.reset_mock()
                run.side_effect = fail_at
                with self.assertRaises(subprocess.CalledProcessError):
                    self.rollout()
                synced = [c.args[0][3] for c in run.call_args_list
                          if c.args[0][:3] == ["argocd", "app", "sync"]]
                self.assertNotIn(blocked, synced)
                self.assertFalse(any(c.args[0][:4] == ["argocd", "app", "wait", "sample"]
                                     for c in run.call_args_list))

    def test_root_failure_stops_rollout(self, run):
        run.side_effect = subprocess.CalledProcessError(1, ["kubectl"])
        with self.assertRaises(subprocess.CalledProcessError):
            self.rollout()
        run.assert_called_once()

    def test_rejects_symlink_before_bootstrap(self, run):
        for directory in (self.policies, self.alerts, self.sample):
            link = directory / "link.yaml"
            link.symlink_to("external.yaml")
            with self.assertRaises(SystemExit):
                self.rollout()
            run.assert_not_called()
            link.unlink()

    def test_rejects_moving_revision(self, run):
        with self.assertRaises(SystemExit):
            deploy("automation", "main", self.policies, self.alerts)
        run.assert_not_called()
