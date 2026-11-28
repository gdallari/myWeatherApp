#!/usr/bin/env bash
# Protects 'main': PR required, every CI job green, no force push, no deletion.
# NOTE: on private repos this needs GitHub Pro/Team (or make the repo public).
#
# The required checks are the job names of .github/workflows/ci.yml
# (factory/tests/test_ci_config.py fails when the two lists differ).
#
# Separation of duties (docs/process.md), two settings a person chooses:
#   REQUIRED_APPROVALS (default 0)  approvals a PR needs. 0 because the factory opens its PRs
#       with your own account and GitHub never lets an author approve their own PR. With a
#       second maintainer set 1: who opens a PR can no longer merge it alone, and CODEOWNERS
#       reviews become mandatory on the protected paths.
#   ENFORCE_ADMINS (default false)  true = the rules hold for administrators too: nobody, you
#       included, can push to main or merge a PR that is not green and approved.
#   make protect-main APPROVALS=1 ADMINS=true
set -euo pipefail
approvals="${REQUIRED_APPROVALS:-0}"
admins="${ENFORCE_ADMINS:-false}"
[[ "$approvals" =~ ^[0-6]$ ]] || { echo "REQUIRED_APPROVALS must be a number from 0 to 6"; exit 1; }
[[ "$admins" =~ ^(true|false)$ ]] || { echo "ENFORCE_ADMINS must be true or false"; exit 1; }
code_owners=$([ "$approvals" -gt 0 ] && echo true || echo false)
repo=$(gh repo view --json nameWithOwner -q .nameWithOwner)
gh api -X PUT "repos/$repo/branches/main/protection" --input - <<JSON
{
  "required_status_checks": {"strict": true, "contexts": ["backend", "frontend", "ui", "factory", "security", "build", "guards"]},
  "enforce_admins": $admins,
  "required_pull_request_reviews": {"required_approving_review_count": $approvals, "require_code_owner_reviews": $code_owners},
  "restrictions": null,
  "allow_force_pushes": false,
  "allow_deletions": false
}
JSON
echo "main protetto su $repo (approvazioni richieste: $approvals, regole valide anche per gli amministratori: $admins)"
