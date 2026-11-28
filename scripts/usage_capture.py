#!/usr/bin/env python3
"""Claude Code status line command that records plan usage for the factory dashboard.

Claude Code passes a JSON payload on stdin to the status line command. For Pro/Max/Ultra
subscribers it includes `rate_limits` (5-hour and 7-day windows: used_percentage, resets_at).
This script saves only those numbers plus a timestamp, never the rest of the payload, to
~/.claude/usage-snapshot.json (or $CLAUDE_USAGE_SNAPSHOT), and prints a short status line.

Enable it in ~/.claude/settings.json:
  {"statusLine": {"type": "command", "command": "python3 /path/to/usage_capture.py",
                  "refreshInterval": 60}}

It never fails: any problem only changes the printed line.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from datetime import datetime, timezone  # timezone.utc: works on Python < 3.11 too
from pathlib import Path

WINDOWS = (("five_hour", "5h"), ("seven_day", "7d"))


def snapshot_path() -> Path:
    custom = os.environ.get("CLAUDE_USAGE_SNAPSHOT")
    return Path(custom) if custom else Path.home() / ".claude" / "usage-snapshot.json"


def save(rate_limits: dict, path: Path) -> None:
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    data: dict = {"captured_at": now, "rate_limits": {}}
    for key, value in rate_limits.items():
        if isinstance(value, dict):
            data["rate_limits"][key] = {
                k: value[k]
                for k in ("used_percentage", "resets_at", "used_usd", "limit_usd", "period")
                if k in value
            }
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".usage-", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    os.replace(tmp, path)


def status_text(payload: dict) -> str:
    model = (payload.get("model") or {}).get("display_name") or ""
    limits = payload.get("rate_limits") or {}
    parts = [
        f"{label} {float(limits[key]['used_percentage']):.0f}%"
        for key, label in WINDOWS
        if isinstance(limits.get(key), dict) and "used_percentage" in limits[key]
    ]
    usage = " · ".join(parts) if parts else "usage n/a"
    return f"{model} | {usage}" if model else usage


def main() -> None:
    try:  # Windows consoles default to a legacy code page; Claude Code reads UTF-8
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    except (AttributeError, ValueError):
        pass
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        print("usage n/a")
        return
    limits = payload.get("rate_limits")
    if isinstance(limits, dict) and limits:
        try:
            save(limits, snapshot_path())
        except OSError:
            pass
    print(status_text(payload))


if __name__ == "__main__":
    main()
