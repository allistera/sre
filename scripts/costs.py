"""Planning estimates and read-only checks for a short-lived regional lab."""

import json
import os
import subprocess
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation


def setting(env, name, default):
    try:
        value = Decimal(env.get(name) or default)
        if value.is_finite() and 0 <= value <= 1000000:
            return value
    except InvalidOperation:
        pass
    raise SystemExit(f"Invalid non-negative value for {name}")


def estimate(plan, env):
    resources = plan.get("planned_values", {}).get("root_module", {}).get("resources", [])
    pool = next((o["values"] for o in resources
                 if o["address"] == "google_container_node_pool.primary"), {})
    configs = pool.get("node_config") or [{}]
    workers = pool.get("node_count")
    rates = {"e2-medium": "0.03", "e2-standard-2": "0.06"}
    rate = rates.get(configs[0].get("machine_type"))
    if not workers or (not rate and not env.get("WORKER_GBP_HOUR")):
        return "Cost estimate unavailable. Check worker count and machine rate.", False
    locations = pool.get("node_locations")
    zones = len(locations) if locations else 3
    count = workers * zones
    worker = setting(env, "WORKER_GBP_HOUR", rate)
    fixed = setting(env, "PLATFORM_GBP_HOUR", "0.06")
    budget = setting(env, "MONTHLY_BUDGET_GBP", "100")
    amount = (worker * count + fixed) * 730
    basis = ("Configured" if env.get("WORKER_GBP_HOUR") and env.get("PLATFORM_GBP_HOUR")
             else "Illustrative")
    text = (f"{basis} estimate for {count} workers over 730 hours "
            f"({zones} {'planned' if locations else 'assumed'} zones) "
            f"**£{amount:.2f}/month** against £{budget:.2f}. "
            "Excludes variable usage, credits and tax.")
    if amount > budget:
        text += f" **Over budget by £{amount - budget:.2f}.**"
    return text, amount > budget


def inventory(label, *args):
    # Capture only projected fields. Never publish cloud CLI output or errors.
    try:
        data = subprocess.run(["gcloud", *args, "--project", os.environ["TF_VAR_project_id"],
                               "--quiet"], capture_output=True, check=True, timeout=90)
        return json.loads(data.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        raise SystemExit(f"Could not inspect {label}") from None


def reminders(name, region, clusters, networks, routers, now, hours):
    cluster = next((c for c in clusters if c["name"] == name and c["location"] == region), None)
    if cluster:
        created = datetime.fromisoformat(cluster["createTime"].replace("Z", "+00:00"))
        age = int((now - created).total_seconds() // 3600)
        message = f"Cluster uptime since creation is {age} hours."
        if age >= hours:
            message += " Review whether to run a manual teardown preview."
        return message, age >= hours
    candidates = []
    if any(net["name"] == name + "-vpc" for net in networks):
        candidates.append("VPC")
    for router in routers:
        if router["name"] == name + "-router" and router["region"].split("/")[-1] == region:
            candidates.append("router")
            if any(n["name"] == name + "-nat" for n in router.get("nats", [])):
                candidates.append("NAT")
    if candidates:
        return "Cluster absent. Review possible orphaned " + ", ".join(candidates) + ".", True
    return "No cluster or matching network resources found.", False


def main():
    clusters = inventory("clusters", "container", "clusters", "list",
                         "--format=json(name,location,createTime)")
    networks = inventory("networks", "compute", "networks", "list", "--format=json(name)")
    routers = inventory("routers", "compute", "routers", "list", "--format=json(name,region,nats)")
    message, warn = reminders(os.environ["TF_VAR_cluster_name"], os.environ["TF_VAR_region"],
                              clusters, networks, routers, datetime.now(timezone.utc),
                              setting(os.environ, "REMIND_AFTER_HOURS", "24"))
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as stream:
        print("### Daily cost review\n\n" + message, file=stream)
    print(("::warning::" if warn else "") + message)


if __name__ == "__main__":
    main()
