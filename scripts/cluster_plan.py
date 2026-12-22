"""Review a redacted Terraform plan and apply only the approved changes."""

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from costs import estimate

CLUSTER = "google_container_cluster.this"
NODE_POOL = "google_container_node_pool.primary"
# Match the resource identities in infrastructure/gke/{main,network}.tf.
# Terraform addresses alone cannot identify the target after a partial teardown.
CLUSTER_RESOURCES = {
    CLUSTER: {"name": "{cluster}", "location": "{region}"},
    NODE_POOL: {
        "name": "primary", "cluster": "{cluster}", "location": "{region}",
    },
    "google_compute_network.this": {"name": "{cluster}-vpc"},
    "google_compute_subnetwork.this": {"name": "{cluster}-subnet", "region": "{region}"},
    "google_compute_router.this": {"name": "{cluster}-router", "region": "{region}"},
    "google_compute_router_nat.this": {
        "name": "{cluster}-nat", "router": "{cluster}-router", "region": "{region}",
    },
}
DESTROY_MODES = ("plan-destroy", "destroy")


def check_request(mode, project, cluster, confirmation):
    if mode not in ("plan", "apply", "drift", "unlock", *DESTROY_MODES):
        raise SystemExit("Unknown operation")
    if mode in ("unlock", "destroy") and confirmation != f"{mode} {project}/{cluster}":
        raise SystemExit("Confirmation must match the operation and project/cluster.")


def check_target(plan, project, cluster, region):
    for item in plan.get("resource_changes", []):
        if item["change"]["actions"] == ["no-op"]:
            continue
        before = item["change"]["before"] or {}
        expected = CLUSTER_RESOURCES.get(item["address"])
        if not expected:
            raise SystemExit("Unexpected resource in teardown plan.")
        if before.get("project") != project:
            raise SystemExit("State project differs from the confirmed target.")
        for field, template in expected.items():
            if before.get(field) != template.format(cluster=cluster, region=region):
                raise SystemExit(f"Unexpected {field} for {item['address']}.")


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
    elif mode in DESTROY_MODES:
        if (mode == "destroy" and not changes) or changes.keys() - CLUSTER_RESOURCES.keys():
            raise SystemExit("Refusing empty destroy or unexpected state resources.")
        if any(change["actions"] != ["delete"] for change in changes.values()):
            raise SystemExit("Destroy must contain deletions only.")
        if (mode == "destroy" and CLUSTER in changes
                and changes[CLUSTER]["before"]["deletion_protection"]):
            raise SystemExit("Deletion protection is enabled. Start a separate unlock run "
                             "and approve it before starting a new destroy run.")
    elif mode == "apply":
        if any(c["actions"] not in (["create"], ["update"], ["read"])
               for c in changes.values()):
            raise SystemExit("Apply cannot remove or replace resources.")

    # Logs for this repository are public. Never output plan JSON or values.
    lines = [f"### GKE {mode}", ""]
    if mode == "plan-destroy":
        lines.append("Preview only. This run cannot unlock or delete resources.")
        if CLUSTER in changes:
            protected = changes[CLUSTER]["before"]["deletion_protection"]
            status = "enabled" if protected else "disabled"
            lines.append(f"Cluster deletion protection is {status}.")
        lines.append("")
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


def unlock_options():
    # Keep state in memory and preserve settings that would otherwise roll out.
    state = json.loads(subprocess.check_output(["terraform", "show", "-json"]))
    resources = state.get("values", {}).get("root_module", {}).get("resources", [])
    values = {r["address"]: r["values"] for r in resources}
    configs = values.get(NODE_POOL, {}).get("node_config")
    if not configs or not configs[0].get("machine_type"):
        raise SystemExit("Cannot determine the primary worker machine type for unlock.")
    if CLUSTER not in values:
        raise SystemExit("Cannot determine the cluster settings for unlock.")
    secret_manager = values[CLUSTER].get("secret_manager_config") or []
    enabled = bool(secret_manager and secret_manager[0]["enabled"])
    return [f"-var=machine_type={configs[0]['machine_type']}",
            f"-var=enable_secret_manager={json.dumps(enabled)}",
            f"-var=kubernetes_version={values[CLUSTER].get('min_master_version') or ''}",
            "-var=preserve_dataplane_on_unlock=true"]


def version_key(version):
    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)-gke\.(\d+)", version or "")
    if not match:
        raise SystemExit("Expected an exact GKE version.")
    return tuple(map(int, match.groups()))


def needs_worker_upgrade(plan):
    changes = {r["address"]: r["change"] for r in plan.get("resource_changes", [])}
    pool = changes.get(NODE_POOL, {}).get("before")
    if not pool:
        return False  # A new node pool inherits the control plane version.
    target = changes[CLUSTER]["after"]["min_master_version"]
    return version_key(pool["version"]) < version_key(target)


def generate_plan(args, binary):
    result = subprocess.run(args, check=False, stdout=subprocess.DEVNULL)
    if result.returncode not in (0, 2):
        raise SystemExit("Terraform failed to generate a plan.")
    return json.loads(subprocess.check_output(["terraform", "show", "-json", binary])), result.returncode


def run(stage):
    env = os.environ
    mode = env["OPERATION"]
    project = env["TF_VAR_project_id"]
    cluster = env["TF_VAR_cluster_name"]
    bucket = env["TF_STATE_BUCKET"]
    check_request(mode, project, cluster, env.get("CONFIRMATION", ""))
    if stage != "plan" and not (stage == "apply" and mode in ("apply", "unlock", "destroy")):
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
        if mode in DESTROY_MODES:
            args.append("-destroy")
        elif mode == "unlock":
            # Keep the full plan so review still rejects any unrelated changes.
            args.extend(unlock_options())
        plan, code = generate_plan(args, binary)
        if mode in ("plan", "apply", "drift") and needs_worker_upgrade(plan):
            # Use refreshed versions, then review and fingerprint the combined plan.
            plan, code = generate_plan([*args, "-var=upgrade_workers=true"], binary)
            if not needs_worker_upgrade(plan):
                raise SystemExit("Worker version changed during planning. Start a fresh run.")
        if mode == "unlock" or mode in DESTROY_MODES:
            check_target(plan, project, cluster, env["TF_VAR_region"])
        summary = review(plan, mode)
        if stage == "plan" and mode in ("plan", "apply", "drift"):
            cost, over = estimate(plan, env)
            summary += "\n\n" + cost
            if over:
                print("::warning::" + cost)
        digest = fingerprint(plan, mode, bucket)
        with open(env["GITHUB_STEP_SUMMARY"], "a") as output:
            print(summary, file=output)
        if stage == "plan":
            if mode == "drift" and code == 2:
                raise SystemExit("Drift detected. Review the job summary.")
            with open(env["GITHUB_OUTPUT"], "a") as output:
                print(f"digest={digest}", file=output)
            return
        if digest != env["APPROVED_DIGEST"]:
            raise SystemExit("Plan changed since review. Start a fresh run.")
        subprocess.run(["terraform", "apply", "-input=false", "-lock-timeout=2m",
                        binary], check=True, stdout=subprocess.DEVNULL)
        if mode == "destroy":
            if subprocess.check_output(["terraform", "state", "list"]).strip():
                raise SystemExit("Resources remain in cluster state. Review before retrying.")
            print("Verified empty cluster state. Bootstrap state was not targeted.")


if __name__ == "__main__":
    run(sys.argv[1])
