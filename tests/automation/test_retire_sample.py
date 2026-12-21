import json
import unittest
from unittest.mock import patch

from retire_sample import DESTINATION, PROJECT, REPO, inventory, remove


class RetireSampleTest(unittest.TestCase):
    def setUp(self):
        spec = {"sourceRepos": [REPO], "destinations": [DESTINATION]}
        self.project = {"spec": spec, "metadata": {"annotations": {
            "kubectl.kubernetes.io/last-applied-configuration": json.dumps({"spec": spec})}}}
        self.workload = {"kind": "Deployment", "apiVersion": "apps/v1", "metadata": {
            "uid": "original", "namespace": "default", "name": "sample",
            "annotations": {"argocd.argoproj.io/tracking-id": "sample:apps/Deployment:default/sample"}}}

    @patch("retire_sample.subprocess.run")
    def test_new_cluster_and_completed_cleanup_are_noops(self, run):
        run.return_value.stdout = ""
        self.assertEqual(inventory(), [])
        run.assert_called_once()
        self.assertIn("get", run.call_args.args[0])

    @patch("retire_sample.subprocess.run")
    @patch("retire_sample.get")
    def test_retry_only_removes_remaining_owned_objects_then_project(self, get, run):
        run.return_value.stdout = '{"items":[]}'
        remaining = {PROJECT: self.project, ("default", "deployments.apps", "sample"): self.workload}
        get.side_effect = lambda *args: remaining.get(args)
        self.assertEqual(inventory(), [("deployments.apps", self.workload), (PROJECT[1], self.project)])
        self.workload["metadata"]["annotations"] = {}
        with self.assertRaisesRegex(SystemExit, "unowned"):
            inventory()
        self.assertTrue(all("delete" not in c.args[0] for c in run.call_args_list))

    @patch("retire_sample.subprocess.run")
    @patch("retire_sample.get")
    def test_shared_project_and_cascading_finalizer_block_cleanup(self, get, run):
        get.return_value = self.project
        run.return_value.stdout = json.dumps({"items": [
            {"spec": {"project": "sample"}, "metadata": {"name": "other"}}]})
        with self.assertRaisesRegex(SystemExit, "Another application"):
            inventory()
        run.return_value.stdout = '{"items":[]}'
        app = {"kind": "Application", "metadata": {"finalizers": ["resources-finalizer.argocd.argoproj.io"],
               "annotations": {"argocd.argoproj.io/tracking-id": "sre:argoproj.io/Application:argocd/sample"}},
               "spec": {"source": {"repoURL": REPO, "path": "sample"},
                        "project": "sample", "destination": DESTINATION}}
        get.side_effect = [self.project, app]
        with self.assertRaisesRegex(SystemExit, "finalizer"):
            inventory()

    @patch("retire_sample.get", return_value=None)
    @patch("retire_sample.subprocess.run")
    def test_delete_requires_original_uid(self, run, get):
        remove("deployments.apps", self.workload)
        self.assertIn("/apis/apps/v1/namespaces/default/deployments/sample", run.call_args.args[0])
        self.assertEqual(json.loads(run.call_args.kwargs["input"])["preconditions"], {"uid": "original"})
        get.assert_called_once_with("default", "deployments.apps", "sample")
