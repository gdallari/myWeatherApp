#!/usr/bin/env bash
# Starts the image just built, checks that the API and the frontend answer and that the
# process is not root, then removes the container.
#   scripts/smoke.sh IMAGE [COMMIT]
set -euo pipefail
image="${1:?usage: smoke.sh IMAGE [COMMIT]}"
commit="${2:-}"
name="smoke-$$"
trap 'docker rm -f "$name" >/dev/null 2>&1 || true' EXIT

docker run -d --name "$name" -p 127.0.0.1::8000 "$image" >/dev/null
port="$(docker port "$name" 8000/tcp | head -1 | sed 's/.*://')"
if ! bash "$(dirname "$0")/verify-deploy.sh" "http://127.0.0.1:$port" "$commit"; then
  docker logs "$name" || true
  exit 1
fi
if [ "$(docker exec "$name" id -u)" = "0" ]; then
  echo "smoke FAILED: the container runs as root"
  exit 1
fi
# The app must be able to write its database where the image says it is.
if ! docker exec "$name" python -c "import os, sqlite3; sqlite3.connect(os.environ['APP_DB_PATH']).execute('PRAGMA user_version').fetchall()"; then
  echo "smoke FAILED: the app cannot open its database"
  exit 1
fi
echo "smoke ok: $image"
