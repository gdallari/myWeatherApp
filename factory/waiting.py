"""What is waiting for a person: explicit requests plus what GitHub labels already say.

Explicit requests live in .factory/waiting.json (local, git-ignored) and are managed with
    python -m factory waiting set "Merge PR #23?" --link https://...
    python -m factory waiting clear          # all, or --id N for one
    python -m factory waiting show
Whoever asks a person something outside GitHub (for example an assistant in a chat) sets one,
and clears it once answered. Automatic items come from the issue labels: an open issue with
factory:needs-human (a question to answer) or factory:pr-open (a pull request to review and merge).
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class WaitItem:
    what: str
    link: str = ""
    since: str = ""  # ISO 8601, UTC
    source: str = "request"  # "request" (set explicitly) or "github" (from labels)
    id: int = 0


def waiting_path(root: Path) -> Path:
    return root / ".factory" / "waiting.json"


def read_requests(root: Path) -> list[WaitItem]:
    try:
        data = json.loads(waiting_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    items = []
    for raw in data if isinstance(data, list) else []:
        if isinstance(raw, dict) and str(raw.get("what", "")).strip():
            items.append(
                WaitItem(
                    what=str(raw["what"]).strip(),
                    link=str(raw.get("link", "")),
                    since=str(raw.get("since", "")),
                    id=int(raw.get("id", 0) or 0),
                )
            )
    return items


def _write(root: Path, items: list[WaitItem]) -> None:
    path = waiting_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = [{k: v for k, v in asdict(i).items() if k != "source"} for i in items]
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".waiting-", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def add_request(root: Path, what: str, link: str = "", now: datetime | None = None) -> WaitItem:
    items = read_requests(root)
    when = (now or datetime.now(UTC)).isoformat(timespec="seconds")
    item = WaitItem(
        what=what.strip(), link=link, since=when, id=max((i.id for i in items), default=0) + 1
    )
    _write(root, [*items, item])
    return item


def clear_requests(root: Path, item_id: int | None = None) -> int:
    """Remove one request (by id) or all of them; returns how many were removed."""
    items = read_requests(root)
    keep = [] if item_id is None else [i for i in items if i.id != item_id]
    _write(root, keep)
    return len(items) - len(keep)


def from_issues(issues: list[dict[str, Any]] | None) -> list[WaitItem]:
    """Items a person must act on, as shown by the factory labels on open issues."""
    out = []
    for issue in issues or []:
        if str(issue.get("state", "OPEN")).upper() != "OPEN":
            continue
        labels = set(issue.get("labels", []))
        number, title = int(issue["number"]), str(issue.get("title", ""))
        since, link = str(issue.get("updatedAt", "")), str(issue.get("url", ""))
        if "factory:needs-human" in labels:
            what = f"Answer issue #{number}: {title}"
        elif "factory:pr-open" in labels:
            what = f"Review and merge the PR for issue #{number}: {title}"
        else:
            continue
        out.append(WaitItem(what=what, link=link, since=since, source="github"))
    return out
