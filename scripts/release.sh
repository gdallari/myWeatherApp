#!/usr/bin/env bash
# Publishes a version: tag vX.Y.Z on the current commit of main and a GitHub release whose
# notes list the merged pull requests. Run by a person (make release VERSION=1.2.0): it is the
# decision to send that commit to production. The tag starts .github/workflows/release.yml.
set -euo pipefail
version="${1:?usage: release.sh X.Y.Z}"
if ! [[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  echo "not a version: '$version' (expected X.Y.Z, e.g. 1.2.0)"
  exit 1
fi
tag="v$version"
stop() {
  echo "release stopped: $1"
  exit 1
}

[ "$(git branch --show-current)" = "main" ] || stop "you are not on main"
[ -z "$(git status --porcelain)" ] || stop "there are uncommitted changes"
git fetch --quiet --tags origin main
commit="$(git rev-parse HEAD)"
[ "$commit" = "$(git rev-parse origin/main)" ] || stop "local main differs from origin/main (git pull)"
if git rev-parse --quiet --verify "refs/tags/$tag" >/dev/null; then
  stop "$tag already exists"
fi

# Every check of this commit must have ended well: CI, and the image built by deliver.yml.
checks="$(gh api "repos/{owner}/{repo}/commits/$commit/check-runs" --paginate \
  -q '.check_runs[] | [.name, (.conclusion // "running")] | @tsv')"
[ -n "$checks" ] || stop "no check has run on $commit"
bad="$(printf '%s\n' "$checks" | awk -F'\t' '$2 != "success" && $2 != "skipped"')"
[ -z "$bad" ] || stop "checks not green on $commit:
$bad"
built="$(printf '%s\n' "$checks" | awk -F'\t' '$1 == "image" && $2 == "success"')"
[ -n "$built" ] || stop "the image of $commit is not in the registry yet (workflow 'deliver')"

# What the factory built in this version and what it cost, before GitHub's list of the merged
# pull requests. Notes that cannot be written never stop a release.
factory_notes="$(python3 -m factory release-notes)" || {
  echo "warning: the factory section of the notes could not be written"
  factory_notes=""
}
gh release create "$tag" --target "$commit" --title "$tag" --generate-notes --notes "$factory_notes"
echo "released $tag ($commit). Production deploy: gh run watch, workflow 'release'."
