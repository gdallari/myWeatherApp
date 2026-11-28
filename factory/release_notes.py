"""What the factory built in a version, and what it cost: a section for the release notes.

Read from GitHub, not from the local ledger: the pull requests merged since the previous version
carry issue, risk, cost and goal in their text (dispatcher._pr_body), so the notes come out the
same on any machine. The cost of an issue is the run that opened the pull request plus the
earlier runs that stopped before one, as the machine that opened it had them in its ledger.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .pulls import FACTORY_BRANCH
from .runner import git

ISSUE = re.compile(r"Closes #(\d+)")
RISK = re.compile(r"\*\*Rischio:\*\* `(\w+)`")
COST = re.compile(r"\*\*Costo:\*\* ([\d.]+) USD")
EARLIER = re.compile(r"\*\*Tentativi precedenti:\*\* ([\d.]+) USD")
GOAL = re.compile(r"\*\*Obiettivo:\*\* (\d+)")


def commits_since_last_version(root: Path) -> set[str]:
    """Commits of HEAD that no earlier version tag (vX.Y.Z) contains."""
    last = git(
        root, "describe", "--tags", "--abbrev=0", "--match", "v[0-9]*", "HEAD", check=False
    ).strip()
    span = f"{last}..HEAD" if last else "HEAD"
    return set(git(root, "rev-list", span).split())


def _found(pattern: re.Pattern[str], text: str, default: str = "-") -> str:
    m = pattern.search(text)
    return m.group(1) if m else default


def section(merged: list[dict[str, Any]], commits: set[str], unit: str = "USD") -> str:
    """Markdown for the release notes ('' when no pull request was merged in the version)."""
    mine = [p for p in merged if (p.get("mergeCommit") or {}).get("oid") in commits]
    if not mine:
        return ""
    built = sorted(
        (p for p in mine if str(p["headRefName"]).startswith(FACTORY_BRANCH)),
        key=lambda p: p["number"],
    )
    head = "## Software factory\n\n"
    if not built:
        return head + f"Nessuna PR della factory in questa versione ({len(mine)} PR unite)."
    rows = []
    total = 0.0
    for p in built:
        body = str(p.get("body", ""))
        cost = float(_found(COST, body, "0")) + float(_found(EARLIER, body, "0"))
        total += cost
        title = str(p["title"]).replace("|", "/")
        rows.append(
            f"| #{_found(ISSUE, body)} | #{p['number']} {title} | {_found(GOAL, body)} "
            f"| {_found(RISK, body)} | {cost:.2f} |"
        )
    return (
        head
        + "| issue | PR | obiettivo | rischio | costo |\n|---|---|---|---|---|\n"
        + "\n".join(rows)
        + f"\n\n{len(built)} PR della factory su {len(mine)} unite in questa versione. "
        f"Costo della factory: **{total:.2f} {unit}**."
    )
