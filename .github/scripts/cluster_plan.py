"""Review a redacted Terraform plan and apply only the approved changes."""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

CLUSTER = "google_container_cluster.this"
CLUSTER_RESOURCES = {
    CLUSTER, "google_container_node_pool.primary", "google_compute_network.this",
    "google_compute_subnetwork.this", "google_compute_router.this",
    "google_compute_router_nat.this",
}


def check_request(mode, project, cluster, confirmation):
    if mode not in ("plan", "deploy", "drift", "unlock", "destroy"):
        raise SystemExit("Unknown operation")
    if mode in ("unlock", "destroy") and confirmation != f"{mode} {project}/{cluster}":
        raise SystemExit("Confirmation must match the operation and project/cluster.")


def check_target(plan, project, cluster, region):
    for item in plan.get("resource_changes", []):
        before = item["change"]["before"]
        if not before:
            continue
        if before.get("project") != project:
            raise SystemExit("State project differs from the confirmed target.")
        if item["address"] == CLUSTER and (
                before["name"] != cluster or before["location"] != region):
            raise SystemExit("State cluster differs from the confirmed target.")


def review(plan, mode):
    if plan.get("errored") or not plan.get("complete", True):
        raise SystemExit("Cannot approve an incomplete plan.")
    changes = {}
    for item in plan.get("resource_changes", []):
        change = item["change"]
        if change["actions"] != ["no-op"]:
            if item["address"] in changes:
                raise SystemExit("Multiple changes at the same address need manual review.")
            changes[item["address"]] = change

    if mode == "unlock":
        if set(changes) != {CLUSTER}:
            raise SystemExit("Unlock must only disable GKE deletion protection.")
        change = changes[CLUSTER]
        before = change["before"]
        if (change["actions"] != ["update"] or not before["deletion_protection"]
                or change["after"] != dict(before, deletion_protection=False)):
            raise SystemExit("Unlock must only disable GKE deletion protection.")
    elif mode == "destroy":
        if not changes or changes.keys() - CLUSTER_RESOURCES:
            raise SystemExit("Refusing empty destroy or unexpected state resources.")
        if any(change["actions"] != ["delete"] for change in changes.values()):
            raise SystemExit("Destroy must contain deletions only.")
        if CLUSTER in changes and changes[CLUSTER]["before"]["deletion_protection"]:
            raise SystemExit("Run and approve unlock before destroy.")
    elif mode == "deploy":
        if any(c["actions"] not in (["create"], ["update"], ["read"])
               for c in changes.values()):
            raise SystemExit("Deployment cannot remove or replace resources.")

    # Logs for this repository are public. Never output plan JSON or values.
    lines = [f"### GKE {mode}", ""]
    for address, change in sorted(changes.items()):
        actions = " / ".join(change["actions"])
        fields = ""
        if change["actions"] == ["update"]:
            before, after = change["before"], change["after"]
            fields = ", ".join(sorted(key for key in before.keys() | after.keys()
                                      if before.get(key) != after.get(key)))
        lines.append(f"- `{address}` {actions} {fields}".rstrip())
    if not changes:
        lines.append("No resource changes.")
    return "\n".join(lines)


def fingerprint(plan, mode, bucket):
    # Regenerate on the approved runner. Never upload a binary plan to a public PR.
    payload = {key: plan.get(key) for key in (
        "variables", "resource_changes", "output_changes", "terraform_version",
    )}
    payload.update(operation=mode, bucket=bucket)
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def run(stage):
    env = os.environ
    mode = env["OPERATION"]
    project = env["TF_VAR_project_id"]
    cluster = env["TF_VAR_cluster_name"]
    bucket = env["TF_STATE_BUCKET"]
    check_request(mode, project, cluster, env.get("CONFIRMATION", ""))
    if stage not in ("plan", "apply") or (stage == "apply" and mode in ("plan", "drift")):
        raise SystemExit("Invalid stage for this operation.")
    env["TF_VAR_deletion_protection"] = "false" if mode in ("unlock", "destroy") else "true"
    if not all((project, cluster, bucket, env["TF_VAR_region"], env["TF_VAR_node_service_account"])):
        raise SystemExit("Missing bootstrap variables.")

    with Path("backend.tf").open("x") as backend:
        backend.write(Path("backend.tf.example").read_text())
    subprocess.run(["terraform", "init", "-input=false", "-lockfile=readonly",
                    f"-backend-config=bucket={bucket}",
                    f"-backend-config=prefix=gke/{project}/{cluster}"], check=True)
    if mode == "drift" and not subprocess.check_output(["terraform", "state", "list"]).strip():
        print("No deployed resources to check.")
        return

    with tempfile.TemporaryDirectory() as temp:
        binary = Path(temp) / "cluster.tfplan"
        args = ["terraform", "plan", "-input=false", "-lock-timeout=2m",
                "-detailed-exitcode", f"-out={binary}"]
        if mode == "destroy":
            args.append("-destroy")
        result = subprocess.run(args, stdout=subprocess.DEVNULL)
        if result.returncode not in (0, 2):
            raise SystemExit("Terraform failed to generate a plan.")
        plan = json.loads(subprocess.check_output(["terraform", "show", "-json", binary]))
        if mode in ("unlock", "destroy"):
            check_target(plan, project, cluster, env["TF_VAR_region"])
        summary = review(plan, mode)
        digest = fingerprint(plan, mode, bucket)
        with open(env["GITHUB_STEP_SUMMARY"], "a") as output:
            print(summary, file=output)
        if stage == "plan":
            if mode == "drift" and result.returncode == 2:
                raise SystemExit("Drift detected. Review the job summary.")
            with open(env["GITHUB_OUTPUT"], "a") as output:
                print(f"digest={digest}", file=output)
            return
        if digest != env["APPROVED_DIGEST"]:
            raise SystemExit("Plan changed since review. Start a fresh run.")
        subprocess.run(["terraform", "apply", "-input=false", "-lock-timeout=2m",
                        binary], check=True, stdout=subprocess.DEVNULL)


if __name__ == "__main__":
    run(sys.argv[1])
