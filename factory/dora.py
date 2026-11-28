"""The four delivery metrics (DORA), computed from what GitHub already records. No LLM.

Sources:
  - production deployments: the GitHub deployments of the `production` environment, created by
    the `production` job of .github/workflows/release.yml (one per release or rollback);
  - incidents: the issues with the label `incident` (.github/ISSUE_TEMPLATE/incident.yml).

Definitions used here, stated once so the numbers can be read without guessing:
  - deployment frequency: successful production deployments per week in the period;
  - lead time for changes: for every commit that reached production for the first time, the
    time from the commit to the deployment; the median is reported;
  - change failure rate: (failed production deployments + incidents opened) / deployments,
    never above 100%;
  - time to restore: for every incident closed in the period, opening to closing; median.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from statistics import median
from typing import Any

from .runner import gh_bin, run

ENVIRONMENT = "production"
INCIDENT_LABEL = "incident"
FAILED_STATES = ("failure", "error")

Api = Callable[[str], Any]


@dataclass(frozen=True)
class Deployment:
    sha: str
    at: datetime
    state: str  # last status reported by the deploy job: success, failure, error, ...
    # Commit times of the changes this deployment put in production for the first time.
    commit_times: tuple[datetime, ...] = ()


@dataclass(frozen=True)
class Incident:
    opened: datetime
    closed: datetime | None


@dataclass(frozen=True)
class Dora:
    days: int
    deployments: int
    failed_deployments: int
    incidents: int
    per_week: float
    lead_time_hours: float | None
    change_failure_rate: float | None
    restore_hours: float | None


def parse_time(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def compute(
    deployments: list[Deployment], incidents: list[Incident], days: int, now: datetime
) -> Dora:
    """Metrics of the last `days` days. None = not enough data to say anything."""
    since = now - timedelta(days=days)
    recent = [d for d in deployments if since <= d.at <= now]
    good = [d for d in recent if d.state == "success"]
    failed = [d for d in recent if d.state in FAILED_STATES]
    opened = [i for i in incidents if since <= i.opened <= now]
    restored = [i for i in incidents if i.closed is not None and since <= i.closed <= now]
    lead = [(d.at - t).total_seconds() / 3600 for d in good for t in d.commit_times]
    attempts = len(good) + len(failed)
    return Dora(
        days=days,
        deployments=len(good),
        failed_deployments=len(failed),
        incidents=len(opened),
        per_week=len(good) / (days / 7),
        lead_time_hours=median(lead) if lead else None,
        change_failure_rate=min(1.0, (len(failed) + len(opened)) / attempts) if attempts else None,
        restore_hours=(
            median((i.closed - i.opened).total_seconds() / 3600 for i in restored if i.closed)
            if restored
            else None
        ),
    )


def fetch_deployments(api: Api) -> list[Deployment]:
    """Production deployments, oldest first, each with the commits it shipped for the first time."""
    raw = api(f"repos/{{owner}}/{{repo}}/deployments?environment={ENVIRONMENT}&per_page=100")
    out: list[Deployment] = []
    shipped: str | None = None  # commit of the last successful deployment before this one
    for item in sorted(raw, key=lambda d: d["created_at"]):
        statuses = api(f"repos/{{owner}}/{{repo}}/deployments/{item['id']}/statuses?per_page=1")
        state = statuses[0]["state"] if statuses else "unknown"
        at = parse_time(statuses[0]["created_at"] if statuses else item["created_at"])
        times: tuple[datetime, ...] = ()
        if state == "success":
            if shipped and shipped != item["sha"]:
                compare = api(f"repos/{{owner}}/{{repo}}/compare/{shipped}...{item['sha']}")
                # A rollback is "behind" the previous deployment: it ships no new commit.
                times = tuple(
                    parse_time(c["commit"]["committer"]["date"]) for c in compare.get("commits", [])
                )
            shipped = item["sha"]
        out.append(Deployment(item["sha"], at, state, times))
    return out


def fetch_incidents(root: Path) -> list[Incident]:
    out = run(
        [
            gh_bin(),
            "issue",
            "list",
            "--label",
            INCIDENT_LABEL,
            "--state",
            "all",
            "--limit",
            "500",
            "--json",
            "createdAt,closedAt",
        ],
        cwd=root,
    ).stdout
    return [
        Incident(
            parse_time(i["createdAt"]),
            parse_time(i["closedAt"]) if i.get("closedAt") else None,
        )
        for i in json.loads(out or "[]")
    ]


def gh_api(root: Path) -> Api:
    def call(path: str) -> Any:
        return json.loads(run([gh_bin(), "api", path], cwd=root).stdout or "null")

    return call


def _hours(value: float | None) -> str:
    if value is None:
        return "n/d"
    return f"{value:.1f} h" if value < 48 else f"{value / 24:.1f} giorni"


def report(d: Dora) -> str:
    rate = "n/d" if d.change_failure_rate is None else f"{d.change_failure_rate:.0%}"
    lines = [
        f"Metriche di consegna (DORA), ultimi {d.days} giorni, ambiente {ENVIRONMENT}",
        f"  Frequenza di deploy          {d.per_week:.2f} a settimana ({d.deployments} riusciti)",
        f"  Tempo dal commit al deploy   {_hours(d.lead_time_hours)} (mediana)",
        f"  Quota di rilasci falliti     {rate}"
        f" ({d.failed_deployments} deploy falliti, {d.incidents} incidenti)",
        f"  Tempo di ripristino          {_hours(d.restore_hours)} (mediana)",
    ]
    if not d.deployments and not d.failed_deployments:
        lines.append(
            "  Nessun deploy in produzione nel periodo: i dati arrivano dal job `production`"
            " di release.yml."
        )
    return "\n".join(lines)


def main(root: Path, days: int) -> str:
    now = datetime.now(UTC)
    return report(compute(fetch_deployments(gh_api(root)), fetch_incidents(root), days, now))
