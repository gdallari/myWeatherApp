"""Monitoring dashboard: one self-contained HTML page built from the ledger, factory.toml,
the GitHub labels and the project journal (docs/JOURNAL.md, optional). Read-only: it never
changes issues, PRs, the ledger or the journal.

    python -m factory dashboard           -> writes .factory/dashboard.html
    python -m factory dashboard --serve   -> http://127.0.0.1:8765, rebuilt on every refresh
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from . import slots
from .config import RISKS, Config
from .ledger import Ledger
from .runner import FactoryError, GitHub
from .waiting import WaitItem, from_issues, read_requests

STAGE_ORDER = ("intake", "implement", "fix", "review", "validate")
# Board columns, left to right. An issue with several factory labels goes in the first
# column of COLUMN_PRIORITY it matches; closed issues go in "closed".
COLUMNS = (
    ("waiting", "Waiting"),
    ("factory:ready", "Ready"),
    ("factory:in-progress", "In progress"),
    ("factory:needs-human", "Needs a human"),
    ("factory:pr-open", "PR open"),
    ("factory:rejected", "Rejected"),
    ("closed", "Closed"),
)
COLUMN_PRIORITY = (
    "factory:in-progress",
    "factory:needs-human",
    "factory:pr-open",
    "factory:ready",
    "factory:rejected",
)
CLOSED_SHOWN = 10
RECENT_RUNS = 25
JOURNAL_PATH = Path("docs") / "JOURNAL.md"
JOURNAL_RECENT = 5
# Activity types of the journal, matched on the "Task" column (first match wins).
# key -> (label, icon, keywords)
JOURNAL_KINDS: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "problem": ("Problem", "!", ("fail", "error", "needs-human", "blocked", "reject", "revert")),
    "merge": ("Merge", "⇥", ("merge",)),
    "review": ("Review", "✓", ("check pr", "review", "verify")),
    "run": ("Factory run", "▶", ("factory run", "start issue", "run issue", "rerun")),
    "issue": ("Issue", "◆", ("create issue", "issue #", "update issue", "close issue")),
    "plan": ("Planning", "✎", ("plan", "mission", "design", "decide")),
    "setup": ("Setup", "⚙", ("install", "setup", "set up", "prerequisite", "config", "template")),
}
JOURNAL_OTHER = ("Other", "•")
# Claude plan usage, saved by scripts/usage_capture.py (status line command).
USAGE_FILE_ENV = "FACTORY_USAGE_FILE"
USAGE_STALE_MINUTES = 30
USAGE_WINDOWS = (("five_hour", "Session (5h)"), ("seven_day", "Week (7d)"))


@dataclass(frozen=True)
class AppEndpoint:
    name: str
    url: str  # what the person opens
    probe: str  # what the dashboard checks to say "running"
    command: str  # how to start it (Makefile target)
    hint: str


def app_endpoints(frontend_port: int = 5173, backend_port: int = 8000) -> tuple[AppEndpoint, ...]:
    """The app the factory builds, as started by the Makefile dev targets on this project's
    ports ([app] in factory.toml), so two projects on one machine never point at each other."""
    web = f"http://localhost:{frontend_port}"
    api = f"http://localhost:{backend_port}"
    return (
        AppEndpoint(
            "Web app",
            web,
            web,
            "make dev-frontend",
            "The app in the browser (Vite dev server, reloads on every change).",
        ),
        AppEndpoint(
            "API docs",
            f"{api}/docs",
            f"{api}/api/health",
            "make dev-backend",
            "Interactive FastAPI docs: try every endpoint with Try it out.",
        ),
    )


APP_ENDPOINTS = app_endpoints()


# --- data -------------------------------------------------------------------------


@dataclass
class Run:
    run_id: str
    issue: int
    started: str
    stages: list[dict[str, Any]] = field(default_factory=list)

    @property
    def risk(self) -> str:
        # The intake entry carries the default risk; later stages carry the assessed one.
        return str(self.stages[-1].get("risk", "-")) if self.stages else "-"

    @property
    def cost(self) -> float:
        return round(sum(float(s.get("cost_usd", 0)) for s in self.stages), 4)

    @property
    def minutes(self) -> float:
        return sum(float(s.get("duration_ms", 0)) for s in self.stages) / 60000

    @property
    def tokens(self) -> tuple[int, int]:
        return (
            sum(int(s.get("input_tokens", 0)) for s in self.stages),
            sum(int(s.get("output_tokens", 0)) for s in self.stages),
        )

    @property
    def failed(self) -> bool:
        return any(not s.get("ok", True) for s in self.stages)


@dataclass
class StageStats:
    name: str
    costs: list[float] = field(default_factory=list)
    cap_use: list[float] = field(default_factory=list)
    seconds: list[float] = field(default_factory=list)
    errors: int = 0
    models: set[str] = field(default_factory=set)

    @property
    def n(self) -> int:
        return len(self.costs)

    @property
    def avg(self) -> float:
        return sum(self.costs) / self.n if self.n else 0.0

    @property
    def max(self) -> float:
        return max(self.costs, default=0.0)

    @property
    def avg_cap_use(self) -> float:
        return sum(self.cap_use) / len(self.cap_use) if self.cap_use else 0.0

    @property
    def avg_seconds(self) -> float:
        return sum(self.seconds) / len(self.seconds) if self.seconds else 0.0


@dataclass(frozen=True)
class JournalEntry:
    number: int
    time: str
    task: str
    detail: str

    @property
    def kind(self) -> str:
        return journal_kind(self.task)


def journal_kind(task: str) -> str:
    text = task.lower()
    return next(
        (key for key, (_, _, words) in JOURNAL_KINDS.items() if any(w in text for w in words)),
        "other",
    )


_UNESCAPED_PIPE = re.compile(r"(?<!\\)\|")


def parse_journal(text: str) -> list[JournalEntry]:
    """Rows of the markdown table '| # | Time | Task | Detail |' (header and junk skipped)."""
    out = []
    for line in text.splitlines():
        cells = [c.strip().replace("\\|", "|") for c in _UNESCAPED_PIPE.split(line.strip())]
        # A table row splits into ['', '#', time, task, detail, ''].
        if len(cells) != 6 or cells[0] or cells[-1] or not cells[1].isdigit():
            continue
        out.append(JournalEntry(int(cells[1]), cells[2], cells[3], cells[4]))
    return out


def read_journal(root: Path) -> tuple[list[JournalEntry], bool]:
    path = root / JOURNAL_PATH
    if not path.is_file():
        return [], False
    return parse_journal(path.read_text(encoding="utf-8")), True


@dataclass(frozen=True)
class PlanWindow:
    label: str
    used: float
    resets_at: datetime | None


@dataclass(frozen=True)
class PlanUsage:
    captured_at: datetime
    windows: list[PlanWindow]


def probe_url(url: str, timeout: float = 0.5) -> bool:
    """True when something answers on the URL with a non-5xx status (local dev servers)."""
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:  # noqa: S310
            return int(response.status) < 500
    except urllib.error.HTTPError as err:
        return err.code < 500
    except (urllib.error.URLError, OSError, ValueError):
        return False


def usage_path() -> Path:
    custom = os.environ.get(USAGE_FILE_ENV)
    return Path(custom) if custom else Path.home() / ".claude" / "usage-snapshot.json"


def read_plan_usage(path: Path) -> PlanUsage | None:
    """The snapshot written by scripts/usage_capture.py, or None if missing or unreadable."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        captured = datetime.fromisoformat(str(data["captured_at"]))
        limits = data.get("rate_limits") or {}
    except (OSError, ValueError, KeyError, TypeError):
        return None
    windows = []
    for key, label in USAGE_WINDOWS:
        w = limits.get(key)
        if not isinstance(w, dict) or "used_percentage" not in w:
            continue
        try:
            used = float(w["used_percentage"])
            resets = (
                datetime.fromtimestamp(float(w["resets_at"]), UTC) if "resets_at" in w else None
            )
        except (TypeError, ValueError, OverflowError, OSError):
            continue
        windows.append(PlanWindow(label, used, resets))
    if captured.tzinfo is None:
        captured = captured.replace(tzinfo=UTC)
    return PlanUsage(captured, windows)


@dataclass
class Snapshot:
    generated: datetime
    repo_name: str
    billing: str
    daily_budget: float
    spent_today: float
    worst_case: dict[str, float]
    allow_high_risk: bool
    running: str | None
    runs: list[Run]
    stages: list[StageStats]
    by_day: list[tuple[str, float]]
    issues: list[dict[str, Any]] | None
    issues_error: str = ""
    journal: list[JournalEntry] = field(default_factory=list)
    journal_found: bool = False
    plan_usage: PlanUsage | None = None
    # (endpoint, running?) for each APP_ENDPOINTS entry; None = not checked.
    app_status: list[tuple[AppEndpoint, bool]] | None = None
    # What a person must do now: explicit requests first, then what the labels say.
    waiting: list[WaitItem] = field(default_factory=list)

    @property
    def total_cost(self) -> float:
        return round(sum(r.cost for r in self.runs), 4)

    @property
    def remaining_today(self) -> float:
        return round(self.daily_budget - self.spent_today, 4)


def fetch_issues(root: Path) -> tuple[list[dict[str, Any]] | None, str]:
    """Issues with their labels from GitHub; (None, reason) when gh is not usable."""
    try:
        return GitHub(root).all_issues(), ""
    except (FactoryError, OSError, ValueError) as err:
        return None, str(err).splitlines()[0] if str(err) else type(err).__name__


def column_of(issue: dict[str, Any]) -> str | None:
    """Board column of an issue. Open issues with no factory label are 'waiting' (backlog
    not yet handed to the factory); closed issues never handled by the factory are hidden."""
    labels = set(issue.get("labels", []))
    is_open = str(issue.get("state", "OPEN")).upper() == "OPEN"
    if not any(lbl.startswith("factory:") for lbl in labels):
        return "waiting" if is_open else None
    if not is_open:
        return "closed"
    return next((lbl for lbl in COLUMN_PRIORITY if lbl in labels), None)


def collect(
    root: Path,
    cfg: Config,
    entries: list[dict[str, Any]],
    issues: list[dict[str, Any]] | None,
    issues_error: str = "",
    now: datetime | None = None,
    days: int = 14,
    plan_usage: PlanUsage | None = None,
    app_status: list[tuple[AppEndpoint, bool]] | None = None,
) -> Snapshot:
    now = now or datetime.now(UTC)
    today = now.date()

    runs: dict[str, Run] = {}
    stats: dict[str, StageStats] = {}
    per_day: dict[str, float] = defaultdict(float)
    for e in entries:
        rid = str(e.get("run_id", "?"))
        run = runs.setdefault(rid, Run(rid, int(e.get("issue", 0)), str(e.get("ts", ""))))
        run.stages.append(e)
        name = str(e.get("stage", "?"))
        st = stats.setdefault(name, StageStats(name))
        cost = float(e.get("cost_usd", 0))
        st.costs.append(cost)
        if float(e.get("cap_usd", 0)) > 0:
            st.cap_use.append(cost / float(e["cap_usd"]))
        st.seconds.append(float(e.get("duration_ms", 0)) / 1000)
        st.errors += 0 if e.get("ok", True) else 1
        if e.get("model"):
            st.models.add(str(e["model"]))
        per_day[str(e.get("ts", ""))[:10]] += cost

    day_list = [(today - timedelta(days=i)).isoformat() for i in range(days - 1, -1, -1)]
    order = {name: i for i, name in enumerate(STAGE_ORDER)}
    in_progress = slots.running(root / ".factory")
    limits = cfg.limits
    journal, journal_found = read_journal(root)
    return Snapshot(
        generated=now,
        repo_name=root.resolve().name,
        billing=cfg.billing_mode,
        daily_budget=float(limits["daily_budget_usd"]),
        spent_today=round(per_day.get(today.isoformat(), 0.0), 4),
        worst_case={r: cfg.worst_case_issue(r) for r in RISKS},
        allow_high_risk=bool(limits.get("allow_high_risk", False)),
        running=", ".join(in_progress) or None,
        runs=sorted(runs.values(), key=lambda r: r.started, reverse=True),
        stages=sorted(stats.values(), key=lambda s: (order.get(s.name, 99), s.name)),
        by_day=[(d, round(per_day.get(d, 0.0), 4)) for d in day_list],
        issues=issues,
        issues_error=issues_error,
        journal=journal,
        journal_found=journal_found,
        plan_usage=plan_usage,
        app_status=app_status,
        waiting=read_requests(root) + from_issues(issues),
    )


# --- rendering ---------------------------------------------------------------------

PHASE_SHORT = {
    "intake": "intake",
    "implement": "impl",
    "fix": "fix",
    "review": "review",
    "validate": "valid",
}

CSS = """
:root{--bg:#f6f7f9;--card:#fff;--fg:#1d2330;--muted:#677084;--line:#e3e6ec;--accent:#3b6fd8;
--ok:#1f8a4c;--warn:#b7791f;--bad:#c53030;--bar:#3b6fd8;--chip:#eef1f6;--todo:#d9dee7}
@media (prefers-color-scheme:dark){:root{--bg:#12151b;--card:#1b2029;--fg:#e6e9ef;--muted:#98a1b3;
--line:#2c3340;--accent:#7aa2f7;--ok:#4cc38a;--warn:#e0b04c;--bad:#f07178;--bar:#7aa2f7;
--chip:#252c38;--todo:#323a48}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.45 system-ui,-apple-system,
"Segoe UI",Roboto,sans-serif}
main{max-width:1600px;margin:0 auto;padding:20px 16px 48px}
header{display:flex;flex-wrap:wrap;gap:8px 16px;align-items:baseline;justify-content:space-between}
h1{font-size:20px;margin:0}h2{font-size:15px;margin:0 0 12px}
.muted{color:var(--muted)}.small{font-size:12px}a{color:var(--accent)}
section{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px;
margin-top:16px}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin-top:16px}
.kpi{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px}
.kpi b{display:block;font-size:22px;margin-top:2px;font-variant-numeric:tabular-nums}
.meter{height:6px;background:var(--chip);border-radius:3px;margin-top:8px;overflow:hidden}
.meter i{display:block;height:100%;background:var(--accent)}
.meter i.warn{background:var(--warn)}.meter i.bad{background:var(--bad)}
.board{display:grid;grid-auto-flow:column;grid-auto-columns:minmax(196px,1fr);gap:12px;
overflow-x:auto;padding-bottom:6px;align-items:start}
.col{background:var(--bg);border-radius:8px;padding:10px;min-height:360px;
border-top:4px solid var(--todo)}
.col.c-ready{border-top-color:var(--accent)}.col.c-progress{border-top-color:var(--warn)}
.col.c-human{border-top-color:var(--bad)}.col.c-pr{border-top-color:var(--ok)}
.col h3{font-size:12px;margin:0 0 10px;color:var(--muted);text-transform:uppercase;
letter-spacing:.04em;display:flex;justify-content:space-between}
.empty{color:var(--muted);font-size:12px;text-align:center;padding:24px 0}
details>summary{list-style:none;cursor:pointer}
details>summary::-webkit-details-marker{display:none}
.caret{display:inline-block;color:var(--muted);transition:transform .15s;margin-left:auto}
details[open]>summary .caret{transform:rotate(90deg)}
.card{background:var(--card);border:1px solid var(--line);border-radius:8px;margin-bottom:8px;
font-size:13px}
.card>summary{padding:9px 10px}
.card[open]{box-shadow:0 2px 10px rgba(0,0,0,.08)}
.ctitle{font-weight:500;line-height:1.35}
.meta{display:flex;flex-wrap:wrap;gap:4px 8px;align-items:center;margin-top:6px;font-size:12px;
color:var(--muted)}
.cbody{border-top:1px solid var(--line);padding:8px 10px 10px}
.phases{display:grid;grid-template-columns:repeat(5,1fr);gap:3px;margin-top:8px}
.ph{font-size:10px;text-align:center;border-radius:3px;padding:2px 0;background:var(--todo);
color:var(--muted);white-space:nowrap}
.ph.ok{background:var(--ok);color:#fff}.ph.err{background:var(--bad);color:#fff}
.ph.live{background:var(--warn);color:#000;animation:pulse 1.4s ease-in-out infinite}
@keyframes pulse{50%{opacity:.55}}
.run{border:1px solid var(--line);border-radius:6px;margin-top:8px}
.run>summary{display:flex;flex-wrap:wrap;gap:4px 8px;align-items:center;padding:6px 8px;
font-size:12px}
.run>.inner{padding:0 8px 8px}
.stage{border-top:1px solid var(--line)}
.stage>summary{display:grid;grid-template-columns:10px 1fr auto auto 12px;gap:8px;
align-items:center;padding:5px 0;font-size:12px;font-variant-numeric:tabular-nums}
.dot{width:8px;height:8px;border-radius:50%;background:var(--ok)}
.stage.err .dot{background:var(--bad)}
dl{display:grid;grid-template-columns:max-content 1fr;gap:2px 12px;margin:2px 0 8px 18px;
font-size:12px}
dt{color:var(--muted)}dd{margin:0;word-break:break-word}
dd.err{color:var(--bad)}
.chip{display:inline-block;background:var(--chip);border-radius:10px;padding:0 7px;font-size:11px;
margin:2px 3px 0 0;white-space:nowrap}
.chip.err{background:var(--bad);color:#fff}.risk-high{color:var(--bad)}.risk-medium{color:var(--warn)}
.risk-low{color:var(--ok)}
.badge{padding:2px 9px;border-radius:12px;font-size:12px;background:var(--chip)}
.badge.live{background:var(--warn);color:#000}
table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}
th,td{text-align:left;padding:6px 8px;border-bottom:1px solid var(--line);vertical-align:top}
th{font-size:12px;color:var(--muted);font-weight:600}td.num,th.num{text-align:right}
.scroll{overflow-x:auto}
svg text{fill:var(--muted);font-size:10px}svg .bar{fill:var(--bar)}
svg .grid{stroke:var(--line)}svg .limit{stroke:var(--bad);stroke-dasharray:4 3}
.notice{background:var(--chip);border-radius:6px;padding:8px 10px;margin:8px 0}
.k-setup{--k:#64748b}.k-plan{--k:#7c5cc4}.k-issue{--k:#3b6fd8}.k-run{--k:#c27c0e}
.k-review{--k:#0f8b8d}.k-merge{--k:#1f8a4c}.k-problem{--k:#c53030}.k-other{--k:#8a93a6}
.kind{display:inline-flex;gap:4px;align-items:center;background:var(--k);color:#fff;
border-radius:10px;padding:1px 8px;font-size:11px;font-weight:600;white-space:nowrap}
.legend{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:12px}
.timeline{list-style:none;margin:0;padding:0}
.timeline li{border-left:4px solid var(--k);background:var(--bg);border-radius:0 8px 8px 0;
padding:8px 12px;margin-bottom:8px}
.timeline .head{display:flex;flex-wrap:wrap;gap:4px 10px;align-items:center;font-size:12px;
color:var(--muted)}
.timeline .task{color:var(--fg);font-weight:600;font-size:13px}
.timeline .detail{margin-top:3px}
#journal-all{margin-top:12px}
#journal-all>summary{display:inline-block;padding:6px 12px;border:1px solid var(--line);
border-radius:6px;font-size:13px;color:var(--accent)}
#journal-all[open]>summary{margin-bottom:10px}
td.kindcell,td.nowrap{white-space:nowrap}
.kpi.plan .pu{display:flex;justify-content:space-between;align-items:baseline;margin-top:6px}
.kpi.plan .pu b{font-size:18px;margin:0}.kpi.plan .meter{margin-top:3px}
.stale{color:var(--warn);font-weight:600}
.col.c-waiting{border-top-color:var(--muted)}
.apps{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:12px}
.app{border:1px solid var(--line);border-radius:8px;padding:10px 12px;background:var(--bg)}
.apphead{display:flex;justify-content:space-between;gap:8px;align-items:baseline;flex-wrap:wrap}
.app .open{display:inline-block;margin:6px 0;font-weight:600;font-size:15px}
.st{font-size:12px;color:var(--muted)}.st.up{color:var(--ok);font-weight:600}
.st.down{color:var(--warn)}
.waiting{margin-top:14px;border-radius:10px;padding:12px 16px;display:grid;gap:6px;
border:1px solid var(--line)}
.waiting.ok{background:var(--card);border-left:6px solid var(--ok)}
.waiting.ok b{color:var(--ok)}
.waiting.need{background:var(--card);border:2px solid var(--warn);border-left-width:6px}
.waiting.need b{color:var(--warn);font-size:16px}
.waiting ul{margin:0;padding-left:18px;display:grid;gap:4px}
.waiting li{display:flex;flex-wrap:wrap;gap:4px 12px;align-items:baseline}
.waiting .wtext{font-weight:600}
"""

COLUMN_CLASS = {
    "waiting": "c-waiting",
    "factory:ready": "c-ready",
    "factory:in-progress": "c-progress",
    "factory:needs-human": "c-human",
    "factory:pr-open": "c-pr",
}

# Keeps <details> open across the auto-refresh and opens the target of #anchor links.
SCRIPT = """
(function(){var K="factory-dashboard-open",R=__REFRESH__;
function openTarget(){var id=decodeURIComponent(location.hash.slice(1));if(!id)return;
var e=document.getElementById(id);if(!e)return;
for(var p=e;p;p=p.parentElement){if(p.tagName==="DETAILS")p.open=true;}
e.scrollIntoView({block:"center"});}
function save(){try{var ids=[].map.call(document.querySelectorAll("details[open][id]"),
function(d){return d.id;});sessionStorage.setItem(K,JSON.stringify(ids));}catch(e){}}
try{JSON.parse(sessionStorage.getItem(K)||"[]").forEach(function(id){
var d=document.getElementById(id);if(d)d.open=true;});}catch(e){}
document.addEventListener("toggle",save,true);
window.addEventListener("hashchange",openTarget);openTarget();
if(R>0)setTimeout(function(){save();location.reload();},R*1000);})();
"""


def _usd(v: float) -> str:
    return f"{v:,.2f}"


def _duration(seconds: float) -> str:
    seconds = int(round(seconds))
    return f"{seconds // 60}m {seconds % 60:02d}s" if seconds >= 60 else f"{seconds}s"


def _meter(fraction: float) -> str:
    pct = max(0.0, min(fraction, 1.0)) * 100
    cls = "bad" if fraction >= 0.9 else "warn" if fraction >= 0.6 else ""
    return f'<div class="meter"><i class="{cls}" style="width:{pct:.0f}%"></i></div>'


def _bar_chart(points: list[tuple[str, float]], limit: float | None) -> str:
    w, h, left, bottom, top_pad = 720, 190, 44, 22, 12
    peak = max((v for _, v in points), default=0.0)
    top = max(peak * 1.15, 0.05)
    show_limit = limit is not None and limit <= top * 2
    if show_limit and limit is not None:
        top = max(top, limit * 1.08)
    plot_h = h - bottom - top_pad
    slot = (w - left) / max(len(points), 1)
    parts = [
        f'<line class="grid" x1="{left}" y1="{h - bottom}" x2="{w}" y2="{h - bottom}"/>',
        f'<text x="{left - 6}" y="{h - bottom}" text-anchor="end">0</text>',
        f'<text x="{left - 6}" y="{top_pad + 8}" text-anchor="end">{_usd(top)}</text>',
    ]
    for i, (label, value) in enumerate(points):
        bh = plot_h * value / top
        x = left + i * slot + slot * 0.2
        y = h - bottom - bh
        parts.append(
            f'<rect class="bar" x="{x:.1f}" y="{y:.1f}" width="{slot * 0.6:.1f}" '
            f'height="{bh:.1f}" rx="2"><title>{escape(label)}: {_usd(value)} USD</title></rect>'
        )
        parts.append(
            f'<text x="{x + slot * 0.3:.1f}" y="{h - 6}" text-anchor="middle">'
            f"{escape(label[5:])}</text>"
        )
    if show_limit and limit is not None:
        ly = h - bottom - plot_h * limit / top
        parts.append(f'<line class="limit" x1="{left}" y1="{ly:.1f}" x2="{w}" y2="{ly:.1f}"/>')
        parts.append(
            f'<text x="{w - 2}" y="{ly - 4:.1f}" text-anchor="end">budget {_usd(limit)}</text>'
        )
    return (
        f'<svg viewBox="0 0 {w} {h}" width="100%" role="img" '
        f'aria-label="Cost per day">{"".join(parts)}</svg>'
    )


def _issue_index(snap: Snapshot) -> dict[int, dict[str, Any]]:
    return {int(i["number"]): i for i in snap.issues or []}


def _runs_by_issue(snap: Snapshot) -> dict[int, list[Run]]:
    out: dict[int, list[Run]] = defaultdict(list)
    for run in snap.runs:  # already newest first
        out[run.issue].append(run)
    return out


def _issue_link(number: int, index: dict[int, dict[str, Any]]) -> str:
    issue = index.get(number)
    if not issue:
        return f"#{number}"
    title = escape(str(issue.get("title", "")))
    return f'<a href="{escape(str(issue.get("url", "#")))}" title="{title}">#{number}</a>'


def _risk_of(issue: dict[str, Any], runs: list[Run]) -> str:
    label = next(
        (lbl.split(":")[1] for lbl in issue.get("labels", []) if lbl.startswith("risk:")), ""
    )
    return label or (runs[0].risk if runs else "")


def _render_kpis(snap: Snapshot) -> str:
    used = snap.spent_today / snap.daily_budget if snap.daily_budget else 0.0
    n = len(snap.runs)
    avg = snap.total_cost / n if n else 0.0
    failed = sum(1 for r in snap.runs if r.failed)
    return (
        '<div class="kpis">'
        f'<div class="kpi"><span class="muted">Spent today (UTC)</span><b>{_usd(snap.spent_today)}'
        f'</b><span class="muted small">of {_usd(snap.daily_budget)} USD</span>{_meter(used)}</div>'
        f'<div class="kpi"><span class="muted">Budget left today</span>'
        f"<b>{_usd(snap.remaining_today)}</b>"
        f'<span class="muted small">worst case low: {_usd(snap.worst_case["low"])}</span></div>'
        f'<div class="kpi"><span class="muted">Total runs</span><b>{n}</b>'
        f'<span class="muted small">{failed} with at least one failed stage</span></div>'
        f'<div class="kpi"><span class="muted">Total cost</span><b>{_usd(snap.total_cost)}</b>'
        f'<span class="muted small">average {_usd(avg)} per run</span></div>'
        f"{_render_plan_usage(snap)}</div>"
    )


def _hm(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%d %b %H:%M UTC")


def _render_plan_usage(snap: Snapshot) -> str:
    usage = snap.plan_usage
    head = '<div class="kpi plan"><span class="muted">Claude plan usage</span>'
    if usage is None:
        return (
            f"{head}<b>–</b><span class='muted small'>No reading yet: enable the status line "
            "capture (<code>scripts/usage_capture.py</code>, see README).</span></div>"
        )
    rows = []
    for w in usage.windows:
        expired = w.resets_at is not None and w.resets_at <= snap.generated
        value = "reset" if expired else f"{w.used:.0f}%"
        when = f"reset at {_hm(w.resets_at)}" if w.resets_at else ""
        if not expired and w.resets_at:
            when = f"resets {_hm(w.resets_at)}"
        rows.append(
            f'<div class="pu"><span>{escape(w.label)}</span><b>{value}</b></div>'
            f"{_meter(0.0 if expired else w.used / 100)}"
            f'<div class="muted small">{when}</div>'
        )
    if not rows:
        rows.append('<div class="muted small">The last reading had no plan limits.</div>')
    age = (snap.generated - usage.captured_at).total_seconds() / 60
    ago = f"{age:.0f} min ago" if age < 120 else f"{age / 60:.1f} h ago"
    stale = (
        ' <span class="stale">stale: open Claude Code to refresh</span>'
        if age > USAGE_STALE_MINUTES
        else ""
    )
    return (
        f"{head}{''.join(rows)}<div class='muted small'>read {_hm(usage.captured_at)} "
        f"({ago}){stale}</div></div>"
    )


def phase_status(run: Run | None, live: bool = False) -> list[tuple[str, str, str]]:
    """(stage, css class, tooltip) for each pipeline phase of a run.

    ok / err from the ledger; the first phase not yet logged is 'live' while the run is in
    progress; anything else is 'todo' (not reached, or not needed: fix only runs on failures).
    """
    cells = []
    live_used = not live
    for name in STAGE_ORDER:
        done = [s for s in run.stages if s.get("stage") == name] if run else []
        if done:
            failed = any(not s.get("ok", True) for s in done)
            cost = sum(float(s.get("cost_usd", 0)) for s in done)
            times = f" ×{len(done)}" if len(done) > 1 else ""
            cls = "err" if failed else "ok"
            tip = f"{name}{times}: {'failed' if failed else 'ok'} · {_usd(cost)} USD"
        elif not live_used and name != "fix":
            cls, tip, live_used = "live", f"{name}: running", True
        else:
            cls, tip = "todo", f"{name}: not run"
        cells.append((name, cls, tip))
    return cells


def _phase_strip(run: Run | None, live: bool) -> str:
    cells = "".join(
        f'<span class="ph {cls}" title="{escape(tip)}">{PHASE_SHORT[name]}</span>'
        for name, cls, tip in phase_status(run, live)
    )
    return f'<div class="phases">{cells}</div>'


def _stage_details(run: Run, i: int, stage: dict[str, Any]) -> str:
    ok = bool(stage.get("ok", True))
    cost = float(stage.get("cost_usd", 0))
    cap = float(stage.get("cap_usd", 0))
    use = f" · {cost / cap * 100:.0f}% of cap" if cap else ""
    secs = float(stage.get("duration_ms", 0)) / 1000
    facts = [
        ("Model", stage.get("model", "-")),
        ("Risk", stage.get("risk", "-")),
        ("Cost", f"{_usd(cost)} / {_usd(cap)} USD{use}"),
        ("Duration", _duration(secs)),
        ("Turns", stage.get("num_turns", "-")),
        ("Input tokens", f"{int(stage.get('input_tokens', 0)):,}"),
        ("Output tokens", f"{int(stage.get('output_tokens', 0)):,}"),
        ("Finished (UTC)", str(stage.get("ts", ""))[:19].replace("T", " ")),
        ("Billing", stage.get("billing", "-")),
    ]
    dl = "".join(f"<dt>{k}</dt><dd>{escape(str(v))}</dd>" for k, v in facts)
    outcome = (
        "<dt>Outcome</dt><dd>ok</dd>"
        if ok
        else f'<dt>Outcome</dt><dd class="err">{escape(str(stage.get("error") or "error"))}</dd>'
    )
    sid = escape(f"stage-{run.run_id}-{i}")
    return (
        f'<details class="stage{"" if ok else " err"}" id="{sid}"><summary>'
        f'<span class="dot"></span><b>{escape(str(stage.get("stage", "?")))}</b>'
        f"<span>{_usd(cost)} USD</span><span class='muted'>{_duration(secs)}</span>"
        f'<span class="caret">▸</span></summary><dl>{dl}{outcome}</dl></details>'
    )


def _run_details(run: Run) -> str:
    tin, tout = run.tokens
    stages = "".join(_stage_details(run, i, s) for i, s in enumerate(run.stages))
    error = ' <span class="chip err">failed</span>' if run.failed else ""
    return (
        f'<details class="run" id="{escape("run-" + run.run_id)}"><summary>'
        f"<code>{escape(run.run_id)}</code>"
        f"<span>{escape(run.started[:16].replace('T', ' '))}</span>"
        f'<span class="risk-{escape(run.risk)}">{escape(run.risk)}</span>'
        f"<b>{_usd(run.cost)} USD</b><span>{run.minutes:.1f} min</span>{error}"
        f'<span class="caret">▸</span></summary>'
        f'<div class="inner"><div class="muted small">{len(run.stages)} stages · tokens '
        f"{tin:,} in / {tout:,} out</div>{stages}</div></details>"
    )


def _issue_card(issue: dict[str, Any], runs: list[Run], live: bool) -> str:
    number = int(issue["number"])
    risk = _risk_of(issue, runs)
    meta = []
    if risk:
        meta.append(f'<span class="chip risk-{escape(risk)}">{escape(risk)}</span>')
    if runs:
        total = sum(r.cost for r in runs)
        meta.append(f"<span>{len(runs)} run · {_usd(total)} USD</span>")
    if issue.get("updatedAt"):
        meta.append(f"<span>{escape(str(issue['updatedAt'])[:10])}</span>")
    meta.append('<span class="caret">▸</span>')
    link = (
        f'<a href="{escape(str(issue["url"]))}" target="_blank" rel="noopener">'
        "Open the issue on GitHub ↗</a>"
        if issue.get("url")
        else ""
    )
    body = "".join(_run_details(r) for r in runs) or (
        '<div class="muted small">No runs in the ledger for this issue yet.</div>'
    )
    return (
        f'<details class="card" id="issue-{number}"><summary>'
        f'<div class="ctitle"><b>#{number}</b> {escape(str(issue.get("title", "")))}</div>'
        f"{_phase_strip(runs[0] if runs else None, live)}"
        f'<div class="meta">{"".join(meta)}</div></summary>'
        f'<div class="cbody">{link}{body}</div></details>'
    )


def _column(key: str, title: str, cards: list[str]) -> str:
    inner = "".join(cards) or '<div class="empty">no issues</div>'
    return (
        f'<div class="col {COLUMN_CLASS.get(key, "")}"><h3><span>{title}</span>'
        f"<span>{len(cards)}</span></h3>{inner}</div>"
    )


def _render_board(snap: Snapshot) -> str:
    by_issue = _runs_by_issue(snap)
    hint = (
        '<p class="muted small">Click an issue to see its runs, then a stage for the '
        "details. Phases: green ok, red failed, yellow running, grey not run.</p>"
    )
    if snap.issues is None:
        reason = escape(snap.issues_error or "gh not available")
        cards = [
            _issue_card({"number": n, "title": f"Issue #{n}"}, runs, False)
            for n, runs in sorted(by_issue.items())
        ]
        return (
            f"<section><h2>Issue status</h2>{hint}"
            f'<div class="notice">Issue status not available: {reason}. '
            "The issues below come from the local ledger only.</div>"
            f'<div class="board">{_column("ledger", "From the ledger", cards)}</div></section>'
        )
    cols: dict[str, list[dict[str, Any]]] = {key: [] for key, _ in COLUMNS}
    for issue in snap.issues:
        col = column_of(issue)
        if col:
            cols[col].append(issue)
    cols["closed"] = sorted(cols["closed"], key=lambda i: str(i.get("updatedAt", "")))[
        -CLOSED_SHOWN:
    ][::-1]
    cols["waiting"].sort(key=lambda i: int(i["number"]))  # oldest first: next to hand over
    html = [f'<section><h2>Issue status</h2>{hint}<div class="board">']
    for key, title in COLUMNS:
        live = key == "factory:in-progress" and snap.running is not None
        cards = [_issue_card(i, by_issue.get(int(i["number"]), []), live) for i in cols[key]]
        html.append(_column(key, title, cards))
    html.append("</div></section>")
    return "".join(html)


def _render_days(snap: Snapshot) -> str:
    return (
        f"<section><h2>Cost per day · last {len(snap.by_day)} days (UTC)</h2>"
        f"{_bar_chart(snap.by_day, snap.daily_budget)}</section>"
    )


def _render_stages(snap: Snapshot) -> str:
    if not snap.stages:
        return ""
    rows = "".join(
        f"<tr><td>{escape(s.name)}</td><td>{escape(', '.join(sorted(s.models)))}</td>"
        f'<td class="num">{s.n}</td><td class="num">{_usd(s.avg)}</td>'
        f'<td class="num">{_usd(s.max)}</td><td class="num">{s.avg_cap_use * 100:.0f}%</td>'
        f'<td class="num">{s.avg_seconds:.0f}s</td><td class="num">{s.errors}</td></tr>'
        for s in snap.stages
    )
    return (
        "<section><h2>Stage</h2>"
        '<p class="muted small">Cap use = cost / the stage budget_usd. '
        "If it stays low over time, you can lower the caps in factory.toml.</p>"
        '<div class="scroll"><table><tr><th>stage</th><th>models</th><th class="num">n</th>'
        '<th class="num">avg USD</th><th class="num">max USD</th>'
        '<th class="num">cap use</th><th class="num">avg duration</th>'
        f'<th class="num">errors</th></tr>{rows}</table></div></section>'
    )


def _stage_chip(stage: dict[str, Any]) -> str:
    ok = bool(stage.get("ok", True))
    tip = f"{stage.get('model', '')} · {stage.get('error', '') or 'ok'}"
    label = f"{stage.get('stage', '?')} {_usd(float(stage.get('cost_usd', 0)))}"
    return f'<span class="chip{"" if ok else " err"}" title="{escape(tip)}">{escape(label)}</span>'


def _render_runs(snap: Snapshot) -> str:
    if not snap.runs:
        return (
            "<section><h2>Recent runs</h2>"
            '<div class="notice">Empty ledger: no runs recorded yet. '
            "Start one with <code>make factory-run ISSUE=N</code>.</div></section>"
        )
    index = _issue_index(snap)
    rows = []
    for r in snap.runs[:RECENT_RUNS]:
        chips = "".join(_stage_chip(s) for s in r.stages)
        tin, tout = r.tokens
        rows.append(
            f"<tr><td><code>{escape(r.run_id)}</code></td><td>{_issue_link(r.issue, index)}</td>"
            f'<td class="risk-{escape(r.risk)}">{escape(r.risk)}</td>'
            f"<td>{escape(r.started[:16].replace('T', ' '))}</td><td>{chips}</td>"
            f'<td class="num">{_usd(r.cost)}</td><td class="num">{r.minutes:.1f}</td>'
            f'<td class="num">{tin:,} / {tout:,}</td>'
            f'<td><a href="#{escape("run-" + r.run_id)}">details</a></td></tr>'
        )
    return (
        f"<section><h2>Recent runs · last {min(len(snap.runs), RECENT_RUNS)}</h2>"
        '<div class="scroll"><table><tr><th>run</th><th>issue</th><th>risk</th>'
        '<th>started (UTC)</th><th>stage</th><th class="num">USD</th><th class="num">min</th>'
        f'<th class="num">tokens in / out</th><th></th></tr>{"".join(rows)}</table></div></section>'
    )


def _render_budget(snap: Snapshot) -> str:
    blocked = "blocked (allow_high_risk=false)"
    rows = "".join(
        f"<tr><td class='risk-{r}'>{r}</td><td class='num'>{_usd(snap.worst_case[r])}</td>"
        f"<td>{blocked if r == 'high' and not snap.allow_high_risk else ''}</td></tr>"
        for r in RISKS
    )
    return (
        "<section><h2>Worst case per issue (from factory.toml)</h2>"
        '<table><tr><th>risk</th><th class="num">USD</th><th></th></tr>'
        f"{rows}</table></section>"
    )


def _render_try_app(snap: Snapshot) -> str:
    status = snap.app_status or [(e, False) for e in APP_ENDPOINTS]
    checked = snap.app_status is not None
    cards = []
    for e, up in status:
        if not checked:
            state = '<span class="st">status not checked</span>'
        elif up:
            state = '<span class="st up">● running</span>'
        else:
            state = '<span class="st down">○ not running</span>'
        cards.append(
            f'<div class="app"><div class="apphead"><b>{escape(e.name)}</b>{state}</div>'
            f'<a class="open" href="{escape(e.url)}" target="_blank" rel="noopener">'
            f"{escape(e.url)} ↗</a>"
            f'<div class="muted small">{escape(e.hint)} Start: <code>{escape(e.command)}</code>'
            "</div></div>"
        )
    return (
        "<section><h2>Try the app</h2>"
        f'<div class="apps">{"".join(cards)}</div>'
        '<p class="muted small">Run the two servers in two terminals from the project folder '
        "(<code>make dev-backend</code>, then <code>make dev-frontend</code>) and open the web "
        "app; it calls the API through the Vite proxy. Automated checks: <code>make gates</code>"
        " (lint, types and every test, the same as CI).</p></section>"
    )


def _inline_md(text: str) -> str:
    """Escape, then render `code` spans (the only markdown the journal uses)."""
    return re.sub(r"`([^`]+)`", r"<code>\1</code>", escape(text))


def _kind_badge(kind: str) -> str:
    label, icon, _ = JOURNAL_KINDS.get(kind, (*JOURNAL_OTHER, ()))
    return f'<span class="kind k-{kind}">{icon} {label}</span>'


def _render_journal(snap: Snapshot) -> str:
    if not snap.journal_found:
        return (
            "<section><h2>Journal</h2>"
            f'<div class="notice">No journal yet. Create <code>{JOURNAL_PATH.as_posix()}</code> '
            "with a table <code>| # | Time (UTC) | Task | Detail |</code> and one row per task "
            "to see it here.</div></section>"
        )
    entries = sorted(snap.journal, key=lambda e: e.number, reverse=True)
    if not entries:
        return (
            f'<section><h2>Journal</h2><div class="notice">{JOURNAL_PATH.as_posix()} has no '
            "entries yet.</div></section>"
        )
    counts: dict[str, int] = defaultdict(int)
    for e in entries:
        counts[e.kind] += 1
    order = [*JOURNAL_KINDS, "other"]
    legend = "".join(
        f"{_kind_badge(k)}<span class='muted small'>{counts[k]}</span>"
        for k in order
        if counts.get(k)
    )
    recent = "".join(
        f'<li class="k-{e.kind}"><div class="head">{_kind_badge(e.kind)}'
        f"<span>#{e.number}</span><span>{escape(e.time)}</span>"
        f'<span class="task">{_inline_md(e.task)}</span></div>'
        f'<div class="detail">{_inline_md(e.detail)}</div></li>'
        for e in entries[:JOURNAL_RECENT]
    )
    rows = "".join(
        f'<tr><td class="num">{e.number}</td><td class="nowrap">{escape(e.time)}</td>'
        f'<td class="kindcell k-{e.kind}">{_kind_badge(e.kind)}</td>'
        f"<td><b>{_inline_md(e.task)}</b></td><td>{_inline_md(e.detail)}</td></tr>"
        for e in entries
    )
    return (
        f"<section><h2>Journal · last {min(len(entries), JOURNAL_RECENT)} of {len(entries)}</h2>"
        f'<div class="legend">{legend}</div><ol class="timeline">{recent}</ol>'
        f'<details id="journal-all"><summary>Show the full journal ({len(entries)} entries)'
        "</summary>"
        '<div class="scroll"><table><tr><th class="num">#</th><th>time (UTC)</th><th>type</th>'
        f"<th>task</th><th>detail</th></tr>{rows}</table></div></details></section>"
    )


def _ago(iso: str, now: datetime) -> str:
    try:
        when = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return ""
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    minutes = max(0, int((now - when).total_seconds() // 60))
    if minutes < 60:
        return f"{minutes} min ago"
    return (
        f"{minutes // 60} h {minutes % 60} min ago"
        if minutes < 1440
        else f"{minutes // 1440} d ago"
    )


def _render_waiting(snap: Snapshot) -> str:
    if not snap.waiting:
        return (
            '<div class="waiting ok" role="status"><b>● Nothing is waiting for you</b>'
            '<span class="muted small">The factory and the assistant can carry on without you.'
            "</span></div>"
        )
    rows = []
    for item in snap.waiting:
        what = escape(item.what)
        text = (
            f'<a href="{escape(item.link)}" target="_blank" rel="noopener">{what} ↗</a>'
            if item.link
            else what
        )
        source = "asked in chat" if item.source == "request" else "from GitHub labels"
        when = _ago(item.since, snap.generated) if item.since else ""
        meta = " · ".join(x for x in (source, f"waiting {when}" if when else "") if x)
        rows.append(
            f'<li><span class="wtext">{text}</span><span class="muted small">{meta}</span></li>'
        )
    n = len(snap.waiting)
    return (
        f'<div class="waiting need" role="alert"><b>▲ Waiting for you · {n}</b>'
        f"<ul>{''.join(rows)}</ul></div>"
    )


def render_html(snap: Snapshot, refresh_seconds: int | None = None) -> str:
    script = SCRIPT.replace("__REFRESH__", str(int(refresh_seconds or 0)))
    status = (
        f'<span class="badge live">run in progress (pid {escape(snap.running)})</span>'
        if snap.running
        else '<span class="badge">no run in progress</span>'
    )
    unit = (
        "Amounts in equivalent USD (subscription)"
        if snap.billing == "subscription"
        else "Amounts in real USD (API)"
    )
    every = f" · refreshes every {int(refresh_seconds)}s" if refresh_seconds else ""
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{f'({len(snap.waiting)}) ' if snap.waiting else ''}Factory dashboard</title>"
        f"<style>{CSS}</style></head><body><main>"
        f"<header><h1>Software factory · {escape(snap.repo_name)}</h1>{status}</header>"
        f'<div class="muted small">Updated {snap.generated.strftime("%Y-%m-%d %H:%M:%S")} UTC'
        f" · {unit}{every}</div>"
        f"{_render_waiting(snap)}{_render_kpis(snap)}{_render_try_app(snap)}{_render_board(snap)}{_render_runs(snap)}"
        f"{_render_days(snap)}{_render_stages(snap)}{_render_budget(snap)}"
        f"{_render_journal(snap)}"
        f"</main><script>{script}</script></body></html>"
    )


# --- entry points ---------------------------------------------------------------------


def build(root: Path, cfg: Config, use_github: bool = True, refresh: int | None = None) -> str:
    ledger = Ledger(root / ".factory" / "ledger.jsonl")
    issues, err = fetch_issues(root) if use_github else (None, "reading from GitHub is turned off")
    usage = read_plan_usage(usage_path())
    endpoints = app_endpoints(cfg.frontend_port, cfg.backend_port)
    status = [(e, probe_url(e.probe)) for e in endpoints]
    snap = collect(root, cfg, ledger.entries(), issues, err, plan_usage=usage, app_status=status)
    return render_html(snap, refresh)


def write(root: Path, cfg: Config, use_github: bool = True) -> Path:
    out = root / ".factory" / "dashboard.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(build(root, cfg, use_github), encoding="utf-8")
    return out


def serve(root: Path, cfg: Config, port: int, use_github: bool = True, refresh: int = 30) -> None:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 (http.server API)
            if self.path.split("?")[0] not in ("/", "/index.html"):
                self.send_error(404)
                return
            page = build(root, cfg, use_github, refresh).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(page)))
            self.end_headers()
            self.wfile.write(page)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"Dashboard on http://127.0.0.1:{port}  (refreshes every {refresh}s, Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
