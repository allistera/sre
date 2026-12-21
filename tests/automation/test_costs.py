from datetime import datetime, timezone
import unittest

from costs import estimate, reminders


class CostTests(unittest.TestCase):
    def test_estimate_and_budget(self):
        pool = {"node_count": 1, "node_config": [{"machine_type": "e2-medium"}]}
        plan = {"planned_values": {"root_module": {"resources": [
            {"address": "google_container_node_pool.primary", "values": pool}]}}}
        text, warning = estimate(plan, {})
        self.assertTrue(warning)
        self.assertIn("Illustrative", text)
        self.assertIn("£109.50", text)
        pool["node_config"][0]["machine_type"] = "e2-standard-2"
        self.assertIn("£175.20", estimate(plan, {})[0])
        self.assertTrue(estimate(plan, {})[1])
        pool["node_config"][0]["machine_type"] = "e2-medium"
        pool["node_locations"] = ["a", "b"]
        self.assertFalse(estimate(plan, {})[1])
        self.assertTrue(estimate(plan, {"MONTHLY_BUDGET_GBP": "50"})[1])
        with self.assertRaises(SystemExit):
            estimate(plan, {"WORKER_GBP_HOUR": "NaN"})
        pool["node_config"][0]["machine_type"] = "other"
        self.assertIn("unavailable", estimate(plan, {})[0])
        self.assertIn("£73.00", estimate(plan, {"WORKER_GBP_HOUR": "0.02"})[0])

    def test_age_and_orphan_scope(self):
        now = datetime(2026, 1, 2, tzinfo=timezone.utc)
        cluster = {"name": "lab", "location": "uk", "createTime": "2026-01-01T00:00:00Z"}
        router = {"name": "lab-router", "region": "regions/uk", "nats": [{"name": "lab-nat"}]}
        self.assertFalse(reminders("lab", "uk", [cluster], [], [router], now, 25)[1])
        self.assertTrue(reminders("lab", "uk", [cluster], [], [router], now, 24)[1])
        self.assertIn("NAT", reminders("lab", "uk", [], [], [router], now, 24)[0])
        self.assertFalse(reminders("lab", "us", [], [], [router], now, 24)[1])
