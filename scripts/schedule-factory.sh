#!/usr/bin/env bash
# Starts `make factory-drain` at fixed times with the crontab of this user, on this machine:
# the same Claude Code and GitHub logins as a run started by hand, no credential anywhere else.
#   scripts/schedule-factory.sh install ["M H DOM MON DOW"]   default: 07:00, Monday to Friday
#   scripts/schedule-factory.sh status
#   scripts/schedule-factory.sh remove
#   scripts/schedule-factory.sh run       what cron calls; also a manual try of the same thing
# A run checks the prerequisites first (make factory-check) and does nothing when they fail or
# when the previous scheduled run is still working. Output: .factory/logs/schedule.log.
# Budget caps and limits are the ones of factory/factory.toml: a schedule never raises them.
# The machine must be on at that time (under WSL: the distribution must be running).
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
mark="# factory-drain $root"
env_file="$root/.factory/schedule.env"
log="$root/.factory/logs/schedule.log"

stop() {
  echo "schedule: $1" >&2
  exit 1
}

others() { crontab -l 2>/dev/null | grep -vF "$mark" || true; }
mine() { crontab -l 2>/dev/null | grep -F "$mark" || true; }

# The new crontab is complete before it replaces the old one: the non-empty arguments, one per line.
write() {
  local line
  for line in "$@"; do
    if [ -n "$line" ]; then echo "$line"; fi
  done | crontab -
}

install() {
  local when="${1:-0 7 * * 1-5}"
  [[ "$when" =~ ^([0-9*/,-]+[[:space:]]+){4}[0-9*/,-]+$ ]] \
    || stop "not a cron time: '$when' (five fields, e.g. \"0 7 * * 1-5\")"
  [[ "$root" != *[\'%]* ]] || stop "the path of the repository contains ' or %: cron cannot use it"
  command -v crontab >/dev/null || stop "crontab not found (install cron)"
  mkdir -p "$(dirname "$log")"
  # cron starts with an almost empty PATH: the one of this shell finds make, uv, node, claude, gh.
  printf 'export PATH=%q\n' "$PATH" > "$env_file"
  write "$(others)" "$when bash '$root/scripts/schedule-factory.sh' run $mark"
  echo "schedule: installed"
  status
}

remove() {
  if [ -n "$(mine)" ]; then write "$(others)"; fi
  rm -f "$env_file"
  echo "schedule: removed"
}

status() {
  local line
  line="$(mine)"
  if [ -z "$line" ]; then
    echo "schedule: not installed for $root"
    return 0
  fi
  echo "schedule: $line"
  if command -v systemctl >/dev/null && ! systemctl is-active --quiet cron 2>/dev/null \
    && ! systemctl is-active --quiet crond 2>/dev/null; then
    echo "schedule: WARNING the cron service does not look active: nothing will start"
  fi
  if [ -f "$log" ]; then
    echo "schedule: last lines of $log"
    tail -n 5 "$log"
  fi
}

run() {
  mkdir -p "$(dirname "$log")"
  exec >>"$log" 2>&1
  [ -f "$env_file" ] && . "$env_file"
  cd "$root"
  exec 9>"$root/.factory/schedule.lock"
  if ! flock -n 9; then
    echo "$(date -Is) skipped: the previous scheduled run is still working"
    return 0
  fi
  echo "$(date -Is) start"
  if ! make --no-print-directory factory-check; then
    echo "$(date -Is) stopped: prerequisites not met, nothing was run"
    return 1
  fi
  local rc=0
  make --no-print-directory factory-drain || rc=$?
  echo "$(date -Is) end exit=$rc"
  return "$rc"
}

case "${1:-}" in
  install) install "${2:-}" ;;
  remove) remove ;;
  status) status ;;
  run) run ;;
  *) stop "usage: schedule-factory.sh install [\"M H DOM MON DOW\"] | status | remove | run" ;;
esac
