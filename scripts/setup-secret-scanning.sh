#!/usr/bin/env bash
# Turns on GitHub's own secret scanning and push protection for this repository: a push that
# contains a known credential is refused by GitHub before it reaches the repository.
# It adds to `make gates-secrets` and to the CI job `guards`, it does not replace them.
# NOTE: free on public repositories; on private ones it needs GitHub Secret Protection. When
# the plan does not allow it the script says so and exits 1: nothing else changes.
set -euo pipefail
repo="$(gh repo view --json nameWithOwner -q .nameWithOwner)"
if ! gh api -X PATCH "repos/$repo" --input - >/dev/null <<'JSON'
{"security_and_analysis": {"secret_scanning": {"status": "enabled"},
                           "secret_scanning_push_protection": {"status": "enabled"}}}
JSON
then
  echo "secret scanning NOT enabled on $repo (the GitHub plan of this repository does not allow it)"
  exit 1
fi
gh api "repos/$repo" -q '.security_and_analysis | "secret scanning: \(.secret_scanning.status // "unknown"), push protection: \(.secret_scanning_push_protection.status // "unknown")"'
