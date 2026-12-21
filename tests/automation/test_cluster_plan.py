import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cluster_plan import (CLUSTER, NODE_POOL, check_request, check_target, fingerprint,
                          needs_worker_upgrade, review, run, unlock_options)


def plan(actions, before=None, after=None, address=CLUSTER):
    return {"resource_changes": [{
        "address": address,
        "change": {"actions": actions, "before": before, "after": after},
    }]}


def version_plan(current, upgrade=False):
    target = "1.37.3-gke.1094000"
    changes = plan(["update"], {}, {"min_master_version": target})
    pool = {"version": current, "node_config": [{"machine_type": "e2-medium"}]}
    resized = {"version": target if upgrade else current, "node_config": [{"machine_type": "e2-standard-2"}]}
    changes["resource_changes"].extend(plan(["update"], pool, resized, NODE_POOL)["resource_changes"])
    return changes


class PlanRulesTest(unittest.TestCase):
    def test_only_upgrade_older_workers(self):
        self.assertFalse(needs_worker_upgrade(plan(["create"])))
        self.assertTrue(needs_worker_upgrade(version_plan("1.36.6-gke.1146000")))
        self.assertTrue(needs_worker_upgrade(version_plan("1.37.3-gke.900000")))
        for current in ("1.37.3-gke.1094000", "1.37.3-gke.1200000", "1.37.10-gke.1000000", "1.38.0-gke.1"):
            self.assertFalse(needs_worker_upgrade(version_plan(current)))
        with self.assertRaisesRegex(SystemExit, "exact GKE version"):
            needs_worker_upgrade(version_plan("unknown"))

    def test_apply_rejects_deletion_replacement_and_forget(self):
        for actions in (["delete"], ["create", "delete"], ["delete", "create"], ["forget"]):
            with self.subTest(actions=actions), self.assertRaises(SystemExit):
                review(plan(actions), "apply")

    def test_only_show_changed_field_names(self):
        summary = review(plan(["update"], {"name": "old"}, {"name": "private"}), "apply")
        self.assertIn("### GKE apply", summary)
        self.assertIn("name", summary)
        self.assertNotIn("private", summary)
        self.assertNotIn("old", summary)

    def test_unlock_and_destroy_require_separate_confirmations(self):
        for mode in ("unlock", "destroy"):
            check_request(mode, "test", "sre", f"{mode} test/sre")
            for confirmation in ("", f"{mode} test/other", "delete"):
                with self.assertRaises(SystemExit):
                    check_request(mode, "test", "sre", confirmation)

    def test_only_unlock_can_disable_protection_for_teardown(self):
        protected = {"deletion_protection": True}
        unlocked = {"deletion_protection": False}
        review(plan(["update"], protected, unlocked), "unlock")
        review(plan(["delete"], unlocked), "destroy")
        with self.assertRaises(SystemExit):
            review(plan(["update"], protected, dict(unlocked, name="other")), "unlock")
        resize = plan(["update"], protected, unlocked)
        resize["resource_changes"].extend(
            plan(["update"], address="google_container_node_pool.primary")["resource_changes"]
        )
        with self.assertRaisesRegex(SystemExit, "only disable"):
            review(resize, "unlock")
        with self.assertRaisesRegex(SystemExit, "separate unlock run"):
            review(plan(["delete"], protected), "destroy")
        with self.assertRaises(SystemExit):
            review(plan(["delete"], address="google_storage_bucket.state"), "destroy")

    def test_teardown_rejects_mismatched_state(self):
        resource = plan(["delete"], {"project": "test", "name": "other", "location": "region"})
        with self.assertRaises(SystemExit):
            check_target(resource, "test", "sre", "region")

    def test_empty_state_allows_preview_only(self):
        self.assertIn("No resource changes", review({}, "plan-destroy"))
        with self.assertRaises(SystemExit):
            review({}, "destroy")

    def test_partial_teardown_checks_remaining_resources_without_cluster(self):
        targets = {
            "google_container_node_pool.primary": {
                "name": "primary", "cluster": "sre", "location": "region",
            },
            "google_compute_network.this": {"name": "sre-vpc"},
            "google_compute_subnetwork.this": {"name": "sre-subnet", "region": "region"},
            "google_compute_router.this": {"name": "sre-router", "region": "region"},
            "google_compute_router_nat.this": {
                "name": "sre-nat", "region": "region", "router": "sre-router",
            },
        }
        for address, fields in targets.items():
            before = dict(fields, project="test")
            remaining = plan(["delete"], before, address=address)
            check_target(remaining, "test", "sre", "region")
            review(remaining, "destroy")
            for key in before:
                with self.subTest(address=address, key=key), self.assertRaises(SystemExit):
                    wrong = plan(["delete"], {**before, key: "other"}, address=address)
                    check_target(wrong, "test", "sre", "region")

    def test_digest_binds_inputs_and_actions_but_ignores_time(self):
        original = plan(["create"])
        digest = fingerprint(original, "apply", "state")
        self.assertEqual(digest, fingerprint(dict(original, timestamp="later"), "apply", "state"))
        self.assertNotEqual(digest, fingerprint(original, "apply", "elsewhere"))
        self.assertNotEqual(digest, fingerprint(original, "destroy", "state"))
        self.assertNotEqual(digest, fingerprint(dict(original, variables={"size": 3}), "apply", "state"))
        self.assertNotEqual(digest, fingerprint(plan(["update"]), "apply", "state"))


class PlanExecutionTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        env = patch.dict(os.environ, {
            "TF_VAR_project_id": "test", "TF_VAR_cluster_name": "sre",
            "TF_VAR_region": "europe-west2", "TF_VAR_node_service_account": "nodes",
            "TF_STATE_BUCKET": "state", "GITHUB_STEP_SUMMARY": str(Path(work.name) / "summary"),
            "GITHUB_OUTPUT": str(Path(work.name) / "output"), "OPERATION": "apply",
        })
        env.start()
        self.addCleanup(env.stop)
        for method in ("read_text", "open"):
            mock = patch.object(Path, method)
            mock.start()
            self.addCleanup(mock.stop)
        runner = patch("cluster_plan.subprocess.run")
        self.runner = runner.start()
        self.addCleanup(runner.stop)
        self.runner.return_value.returncode = 2
        show = patch("cluster_plan.subprocess.check_output", return_value=json.dumps(plan(["create"])))
        self.show = show.start()
        self.addCleanup(show.stop)

    def commands(self):
        return [call.args[0][1] for call in self.runner.call_args_list]

    def test_drift_fails_without_apply(self):
        os.environ["OPERATION"] = "drift"
        with self.assertRaisesRegex(SystemExit, "Drift detected"):
            run("plan")
        self.assertNotIn("apply", self.commands())
        with self.assertRaises(SystemExit):
            run("apply")

    def test_approved_digest_required_for_apply(self):
        os.environ["APPROVED_DIGEST"] = "stale"
        with self.assertRaisesRegex(SystemExit, "Plan changed"):
            run("apply")
        self.assertNotIn("apply", self.commands())
        os.environ["APPROVED_DIGEST"] = fingerprint(plan(["create"]), "apply", "state")
        run("apply")
        self.assertEqual(self.commands().count("apply"), 1)

    def test_review_and_apply_the_combined_plan(self):
        first = version_plan("1.36.6-gke.1146000")
        combined = version_plan("1.36.6-gke.1146000", upgrade=True)
        self.show.side_effect = [json.dumps(first), json.dumps(combined)] * 2
        run("plan")
        os.environ["APPROVED_DIGEST"] = fingerprint(combined, "apply", "state")
        run("apply")
        self.assertEqual(self.commands(), ["init", "plan", "plan", "init", "plan", "plan", "apply"])
        for index in (2, 5):
            self.assertIn("-var=upgrade_workers=true", self.runner.call_args_list[index].args[0])

    def test_auto_upgrade_race_stops_before_apply(self):
        self.show.side_effect = [json.dumps(version_plan("1.36.6-gke.1146000")),
                                 json.dumps(version_plan("1.37.4-gke.1117000", upgrade=True))]
        with self.assertRaisesRegex(SystemExit, "Worker version changed"):
            run("apply")
        self.assertNotIn("apply", self.commands())

    def test_unlock_preserves_worker_size_and_dataplane_for_review_and_apply(self):
        os.environ.update(OPERATION="unlock", CONFIRMATION="unlock test/sre")
        pool = {
            "address": "google_container_node_pool.primary",
            "values": {"node_config": [{"machine_type": "e2-standard-2"}]},
        }
        cluster = {"address": CLUSTER, "values": {"secret_manager_config": [{"enabled": False}]}}
        state = json.dumps({"values": {"root_module": {"resources": [pool, cluster]}}})
        before = {"project": "test", "name": "sre", "location": "europe-west2",
                  "deletion_protection": True}
        unlock = plan(["update"], before, dict(before, deletion_protection=False))
        self.show.side_effect = [state, json.dumps(unlock)] * 2
        run("plan")
        os.environ["APPROVED_DIGEST"] = fingerprint(unlock, "unlock", "state")
        run("apply")
        self.assertEqual(self.commands(), ["init", "plan", "init", "plan", "apply"])
        for call in self.runner.call_args_list:
            args = call.args[0]
            if args[1] == "plan":
                self.assertIn("-var=machine_type=e2-standard-2", args)
                self.assertIn("-var=enable_secret_manager=false", args)
                self.assertIn("-var=kubernetes_version=", args)
                self.assertNotIn("-var=upgrade_workers=true", args)
                self.assertIn("-var=preserve_dataplane_on_unlock=true", args)
                self.assertFalse(any(arg.startswith("-target") for arg in args))

    def test_unlock_after_managed_services_rollout(self):
        self.show.return_value = json.dumps({"values": {"root_module": {"resources": [
            {"address": CLUSTER, "values": {"secret_manager_config": [{"enabled": True}],
                                           "min_master_version": "1.37.3-gke.1094000"}},
            {"address": "google_container_node_pool.primary",
             "values": {"node_config": [{"machine_type": "e2-standard-2"}]}},
        ]}}})
        options = unlock_options()
        self.assertIn("-var=enable_secret_manager=true", options)
        self.assertIn("-var=kubernetes_version=1.37.3-gke.1094000", options)

    def test_unlock_stops_without_a_recorded_machine_type(self):
        os.environ.update(OPERATION="unlock", CONFIRMATION="unlock test/sre")
        self.show.return_value = b"{}"
        with self.assertRaisesRegex(SystemExit, "machine type"):
            run("plan")
        self.assertEqual(self.commands(), ["init"])

    def test_destroy_preview_never_applies_or_unlocks(self):
        os.environ["OPERATION"] = "plan-destroy"
        protected = plan(["delete"], {
            "project": "test", "name": "sre", "location": "europe-west2",
            "deletion_protection": True,
        })
        self.show.return_value = json.dumps(protected)
        run("plan")
        self.assertIn("-destroy", self.runner.call_args.args[0])
        self.assertEqual(os.environ["TF_VAR_deletion_protection"], "true")
        with open(os.environ["GITHUB_STEP_SUMMARY"]) as summary:
            self.assertIn("deletion protection is enabled", summary.read())
        with self.assertRaises(SystemExit):
            run("apply")
        self.assertNotIn("apply", self.commands())

    def test_approved_destroy_applies_saved_plan_and_verifies_state(self):
        os.environ.update(OPERATION="destroy", CONFIRMATION="destroy test/sre")
        unlocked = plan(["delete"], {
            "project": "test", "name": "sre", "location": "europe-west2",
            "deletion_protection": False,
        })
        os.environ["APPROVED_DIGEST"] = fingerprint(unlocked, "destroy", "state")
        self.show.side_effect = [json.dumps(unlocked), b""]
        run("apply")
        self.assertEqual(self.commands(), ["init", "plan", "apply"])
        args = self.runner.call_args_list[1].args[0]
        self.assertIn("-destroy", args)
        self.assertIn(f"-out={self.runner.call_args.args[0][-1]}", args)
        self.show.assert_called_with(["terraform", "state", "list"])

    def test_destroy_reports_remaining_resources(self):
        os.environ.update(OPERATION="destroy", CONFIRMATION="destroy test/sre")
        remaining = plan(["delete"], {"project": "test", "name": "sre-vpc"},
                         address="google_compute_network.this")
        os.environ["APPROVED_DIGEST"] = fingerprint(remaining, "destroy", "state")
        self.show.side_effect = [json.dumps(remaining), b"google_compute_network.this\n"]
        with self.assertRaisesRegex(SystemExit, "Resources remain"):
            run("apply")
