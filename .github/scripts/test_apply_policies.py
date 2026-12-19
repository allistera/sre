import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import call, patch

from apply_policies import deploy


@patch("apply_policies.subprocess.run")
class PolicyDeploymentTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_checks_all_manifests_before_applying(self, run):
        policy = self.root / "resources" / "nested folder" / "policy.yaml"
        alert = self.root / "monitoring" / "alert.yaml"
        for path in (policy, alert, self.root / "other.yml", self.root / "other.json"):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("kind: ConfigMap\n")
        (self.root / "empty.yaml").touch()
        deploy(self.root, check_only=True)
        run.assert_not_called()
        deploy(self.root)
        args = ["-f", str(alert), "-f", str(policy)]
        self.assertEqual(run.call_args_list, [
            call(["kubectl", "apply", "--dry-run=server", *args], check=True),
            call(["kubectl", "apply", *args], check=True),
        ])

    def test_no_manifests_blocks_provisioning(self, run):
        (self.root / "empty.yaml").write_text("---\n# placeholder\n")
        with self.assertRaises(SystemExit):
            deploy(self.root, check_only=True)
        run.assert_not_called()

    def test_failed_dry_run_stops_rollout(self, run):
        (self.root / "rule.yaml").write_text("kind: ConfigMap\n")
        run.side_effect = subprocess.CalledProcessError(1, "kubectl")
        with self.assertRaises(subprocess.CalledProcessError):
            deploy(self.root)
        run.assert_called_once()
        self.assertIn("--dry-run=server", run.call_args.args[0])
