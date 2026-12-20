#!/usr/bin/env bash
# Run after bootstrap apply as the bootstrap operator, from a trusted checkout.
set -euo pipefail
cd "$(dirname "$0")"
repo=allistera/sre
test "$(gh api "repos/$repo" --jq '.id')" = 1503518526

# Do not enable federation for jobs missing the expected environment protections.
for environment in terraform-plan terraform-apply kubernetes-deployer; do
  endpoint="repos/$repo/environments/$environment"
  gh api "$endpoint" | jq -e --arg name "$environment" '
    .deployment_branch_policy.custom_branch_policies and
    ($name == "terraform-plan" or
      (.can_admins_bypass == false and
       [.protection_rules[] | select(.type == "required_reviewers")
        | .reviewers[].reviewer.id] == [80728]))
  ' >/dev/null
  gh api "$endpoint/deployment-branch-policies" | jq -e '
    .total_count == 1 and .branch_policies[0].type == "branch" and
    .branch_policies[0].name == "main"
  ' >/dev/null
done

settings=$(terraform output -json github_variables)
project=$(jq -er .GCP_PROJECT_ID <<<"$settings")
cluster=$(jq -er .GKE_CLUSTER_NAME <<<"$settings")
bucket=$(jq -er .TF_STATE_BUCKET <<<"$settings")

# The GCS backend creates the initial empty state on first access. Run this
# with operator credentials so the plan identity never needs state write access.
temp=$(mktemp -d)
trap 'rm -rf "$temp"' EXIT
cp ../kubernetes-cluster/backend.tf.example "$temp/backend.tf"
export TF_WORKSPACE=default
terraform -chdir="$temp" init -input=false -backend-config="bucket=$bucket" \
  -backend-config="prefix=gke/$project/$cluster"
terraform -chdir="$temp" state pull >/dev/null

# Set the schedule trigger variable last. Only publish the known non-secret keys.
for key in GKE_REGION GKE_CLUSTER_NAME TF_STATE_BUCKET GKE_NODE_SERVICE_ACCOUNT \
  GCP_WORKLOAD_IDENTITY_PROVIDER GCP_PLAN_SERVICE_ACCOUNT \
  GCP_TERRAFORM_SERVICE_ACCOUNT GCP_POLICY_SERVICE_ACCOUNT GCP_PROJECT_ID; do
  value=$(jq -er --arg key "$key" '.[$key] | select(length > 0)' <<<"$settings")
  gh variable set "$key" --repo "$repo" --body "$value"
  test "$(gh variable get "$key" --repo "$repo")" = "$value"
  echo "Verified $key"
done
