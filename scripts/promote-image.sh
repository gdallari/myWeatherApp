#!/usr/bin/env bash
# CI only (release.yml): gives the version name to the image already built for the commit of
# the tag. Nothing is rebuilt: production runs the image that staging has already run.
# Fails when that commit has no image, i.e. it never went through main and deliver.yml.
#   scripts/promote-image.sh vX.Y.Z      (the checkout must be at the tag)
set -euo pipefail
: "${GITHUB_REPOSITORY:?}" "${GITHUB_ACTOR:?}" "${GH_TOKEN:?}" "${GITHUB_OUTPUT:?}"
version="${1:?usage: promote-image.sh vX.Y.Z}"
if ! [[ "$version" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  echo "not a version: '$version' (expected vX.Y.Z)"
  exit 1
fi
image="ghcr.io/${GITHUB_REPOSITORY,,}"
commit="$(git rev-parse HEAD)"

echo "$GH_TOKEN" | docker login ghcr.io -u "$GITHUB_ACTOR" --password-stdin
# With SIGN_IMAGE=true only an image signed by deliver.yml on main becomes a version: one
# pushed to the registry in any other way has no such signature and stops the release here.
if [ "${SIGN_IMAGE:-}" = "true" ]; then
  digest="$(docker buildx imagetools inspect "$image:$commit" --format '{{.Manifest.Digest}}')"
  cosign verify "$image@$digest" \
    --certificate-oidc-issuer https://token.actions.githubusercontent.com \
    --certificate-identity "https://github.com/$GITHUB_REPOSITORY/.github/workflows/deliver.yml@refs/heads/main" \
    >/dev/null
  echo "signature verified: $image@$digest"
fi
docker buildx imagetools create -t "$image:$version" "$image:$commit"
{
  echo "image=$image:$version"
  echo "commit=$commit"
} >> "$GITHUB_OUTPUT"
echo "promoted $image:$commit -> $image:$version"
