#!/usr/bin/env bash
# Checks a running app: it answers, it is ready, it runs the expected commit, it serves the
# frontend. Used on the image just built (scripts/smoke.sh) and after every deploy.
#   scripts/verify-deploy.sh URL [COMMIT]      VERIFY_TIMEOUT=seconds (default 90)
set -euo pipefail
url="${1:?usage: verify-deploy.sh URL [COMMIT]}"
url="${url%/}"
commit="${2:-}"
deadline=$((SECONDS + ${VERIFY_TIMEOUT:-90}))

running_commit() {
  curl -fsS --max-time 5 "$url/api/version" 2>/dev/null \
    | python3 -c "import json, sys; print(json.load(sys.stdin)['commit'])" 2>/dev/null || true
}

# A rollout takes time: the old version may answer for a while before the new one does.
while true; do
  running="$(running_commit)"
  if [ -n "$running" ] && { [ -z "$commit" ] || [ "$running" = "$commit" ]; }; then
    break
  fi
  if [ "$SECONDS" -ge "$deadline" ]; then
    echo "verify FAILED: $url runs commit '${running:-no answer}', expected '${commit:-any}'"
    exit 1
  fi
  sleep 3
done
curl -fsS --max-time 5 -o /dev/null "$url/api/health"
curl -fsS --max-time 5 -o /dev/null "$url/api/ready"
curl -fsS --max-time 5 -o /dev/null "$url/"
echo "verify ok: $url runs commit $running"
