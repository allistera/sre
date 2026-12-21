import json
import subprocess
import unittest
from pathlib import Path

CHECK = Path(__file__).resolve().parents[2] / "infrastructure/bootstrap/check-environment.jq"


class EnvironmentTest(unittest.TestCase):
    def test_only_apply_requires_a_reviewer(self):
        approval = {
            "type": "required_reviewers",
            "prevent_self_review": False,
            "reviewers": [{"reviewer": {"id": 80728}}],
        }
        for name in ("terraform-plan", "terraform-apply", "kubernetes-deployer"):
            for required in (True, False):
                with self.subTest(name=name, required=required):
                    rules = [{"type": "branch_policy"}]
                    if required:
                        rules.append(approval)
                    environment = {
                        "deployment_branch_policy": {"custom_branch_policies": True},
                        "can_admins_bypass": False,
                        "protection_rules": rules,
                    }
                    result = subprocess.check_output(
                        ["jq", "--arg", "name", name, "-f", CHECK],
                        input=json.dumps(environment), text=True,
                    )
                    self.assertEqual(json.loads(result), required == (name == "terraform-apply"))
