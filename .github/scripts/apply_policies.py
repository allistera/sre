"""Check or deploy every policy manifest from the repository root."""

import argparse
import subprocess
from pathlib import Path


def deploy(directory, check_only=False):
    files = []
    for path in sorted(directory.rglob("*.yaml")):
        if path.is_symlink():
            raise SystemExit(f"Refusing to deploy a symlink: {path}")
        if not path.is_file():
            continue
        lines = (line.strip() for line in path.read_text().splitlines())
        if not any(
            line not in ("", "---", "...") and not line.startswith("#")
            for line in lines
        ):
            print(f"Skipping empty manifest: {path}")
            continue
        files.extend(["-f", str(path)])

    if not files:
        raise SystemExit(f"No non-empty .yaml manifests in {directory}")
    if check_only:
        return

    subprocess.run(["kubectl", "apply", "--dry-run=server", *files], check=True)
    subprocess.run(["kubectl", "apply", *files], check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-only", action="store_true")
    deploy(Path("kubernetes-policies"), parser.parse_args().check_only)
