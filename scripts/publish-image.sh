#!/usr/bin/env bash
# CI only (deliver.yml): builds the image of this commit and pushes it to the GitHub Container
# Registry as  ghcr.io/<owner>/<repo>:<commit>, with its SBOM and build provenance attached.
# One image per commit of main, never overwritten by a later build of another commit.
set -euo pipefail
: "${GITHUB_REPOSITORY:?}" "${GITHUB_SHA:?}" "${GITHUB_ACTOR:?}" "${GH_TOKEN:?}" "${GITHUB_OUTPUT:?}"
image="ghcr.io/${GITHUB_REPOSITORY,,}"

echo "$GH_TOKEN" | docker login ghcr.io -u "$GITHUB_ACTOR" --password-stdin
# The default builder cannot attach SBOM and provenance: use a container builder.
docker buildx create --use >/dev/null
docker buildx build --push --sbom=true --provenance=mode=max \
  --build-arg APP_COMMIT="$GITHUB_SHA" --build-arg APP_VERSION="${GITHUB_SHA:0:12}" \
  -t "$image:$GITHUB_SHA" .
# Signature (repository variable SIGN_IMAGE=true, docs/process.md): cosign signs the digest
# with the short-lived identity of this workflow, no key to keep. release.yml checks it.
if [ "${SIGN_IMAGE:-}" = "true" ]; then
  digest="$(docker buildx imagetools inspect "$image:$GITHUB_SHA" --format '{{.Manifest.Digest}}')"
  cosign sign --yes "$image@$digest"
  echo "signed $image@$digest"
fi
echo "image=$image:$GITHUB_SHA" >> "$GITHUB_OUTPUT"
echo "published $image:$GITHUB_SHA"
