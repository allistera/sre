.deployment_branch_policy.custom_branch_policies and
(.can_admins_bypass == false) and
([.protection_rules[] | select(.type == "required_reviewers")] |
  if $name == "terraform-apply" then
    length == 1 and .[0].prevent_self_review == false and
    [.[0].reviewers[].reviewer.id] == [80728]
  else
    length == 0
  end)
