# /// script
# dependencies = ["PyYAML==6.0.3"]
# ///
"""Run Prometheus tests against the same rule groups that Argo CD deploys."""

import subprocess
import tempfile
from pathlib import Path

import yaml

with tempfile.TemporaryDirectory() as directory:
    work = Path(directory)
    for manifest in Path("observability/alerts").glob("*.yaml"):
        rule = yaml.safe_load(manifest.read_text())
        (work / manifest.name).write_text(yaml.safe_dump(rule["spec"]))
    tests = sorted(Path("tests/observability").glob("*.yaml"))
    if not tests:
        raise SystemExit("No alert tests found")
    for test in tests:
        (work / test.name).write_bytes(test.read_bytes())
        subprocess.run(["promtool", "test", "rules", test.name], cwd=work, check=True)
