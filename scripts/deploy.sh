#!/usr/bin/env bash
# Puts one image on one environment. The only place that knows WHERE the app runs.
#   scripts/deploy.sh local|staging|production IMAGE
#
# local      runs the image on this machine with Docker (make deploy-local).
# staging    called by .github/workflows/deliver.yml after every merge on main.
# production called by .github/workflows/release.yml for a version, after the approval.
#
# The template does not choose a platform: write deploy_remote() for yours (examples below)
# and set the repository variable DEPLOY_ENABLED=true. Until then the deploy jobs are skipped.
# Rules that keep the pipeline honest:
#   - deploy the image you are given, never build here;
#   - end with a non-zero exit code when the platform refuses the change;
#   - no secrets in this file: the workflows pass them as environment variables.
set -euo pipefail
target="${1:?usage: deploy.sh local|staging|production IMAGE}"
image="${2:?usage: deploy.sh local|staging|production IMAGE}"

deploy_local() {
  local port="${APP_PORT:-8080}"
  docker rm -f app-local >/dev/null 2>&1 || true
  # The database lives in a named volume: it survives the container this deploy replaces.
  docker run -d --name app-local --restart unless-stopped -p "127.0.0.1:$port:8000" \
    -v app-local-data:/data "$image" >/dev/null
  echo "deployed $image on http://127.0.0.1:$port (data in the volume app-local-data)"
}

deploy_remote() {
  # Examples (one line is usually enough, the image is already in the registry):
  #   Azure Container Apps:  az containerapp update -n "app-$target" -g "$RESOURCE_GROUP" --image "$image"
  #   Google Cloud Run:      gcloud run deploy "app-$target" --image "$image" --region "$REGION"
  #   Server with Docker:    ssh "$DEPLOY_HOST" "docker pull $image && APP_IMAGE=$image ./restart-app.sh"
  #   Kubernetes:            kubectl -n "$target" set image deployment/app app="$image" && kubectl -n "$target" rollout status deployment/app
  echo "::error::scripts/deploy.sh: no deploy written for '$target' (see deploy_remote)"
  exit 1
}

case "$target" in
  local) deploy_local ;;
  staging | production) deploy_remote ;;
  *)
    echo "unknown environment '$target'"
    exit 1
    ;;
esac
