#!/usr/bin/env bash
# Creates the GitHub environments used by the deploy jobs. Idempotent.
#   staging     no approval: every merge on main goes there.
#   production  a named person must approve each deploy (default: you).
# NOTE: required reviewers on private repositories depend on the GitHub plan; when the plan
# does not allow them the script says so and production stays WITHOUT approval.
#   REVIEWER=<github login> scripts/setup-environments.sh
set -euo pipefail
repo="$(gh repo view --json nameWithOwner -q .nameWithOwner)"
reviewer="${REVIEWER:-$(gh api user -q .login)}"
reviewer_id="$(gh api "users/$reviewer" -q .id)"

gh api -X PUT "repos/$repo/environments/staging" >/dev/null
echo "staging: ready"
if gh api -X PUT "repos/$repo/environments/production" --input - >/dev/null <<JSON
{"reviewers": [{"type": "User", "id": $reviewer_id}], "prevent_self_review": false}
JSON
then
  echo "production: ready, every deploy waits for the approval of $reviewer"
else
  gh api -X PUT "repos/$repo/environments/production" >/dev/null
  echo "production: created WITHOUT approval (this GitHub plan does not allow required reviewers here)"
  exit 1
fi
echo "Next: set the variable APP_URL in each environment and DEPLOY_ENABLED=true on the repository."
