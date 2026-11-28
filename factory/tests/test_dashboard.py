"""Dashboard: aggregation from the ledger, issue board, HTML escaping. No network."""

import json
import re
from datetime import UTC, datetime
from pathlib import Path

import pytest

from factory import dashboard
from factory.config import Config

FAKES = Path(__file__).parent / "fakes"
NOW = datetime(2026, 3, 10, 12, 0, tzinfo=UTC)


def entry(run_id, issue, stage, cost, ts, ok=True, risk="low", cap=1.0):
    return {
        "ts": ts,
        "run_id": run_id,
        "issue": issue,
        "stage": stage,
        "model": "sonnet",
        "risk": risk,
        "cap_usd": cap,
        "cost_usd": cost,
        "duration_ms": 60000,
        "num_turns": 3,
        "input_tokens": 1000,
        "output_tokens": 100,
        "ok": ok,
        "error": "" if ok else "boom",
    }


ENTRIES = [
    entry("r1", 1, "intake", 0.10, "2026-03-09T09:00:00+00:00", risk="medium"),
    entry("r1", 1, "implement", 1.50, "2026-03-09T09:05:00+00:00", cap=3.0),
    entry("r1", 1, "review", 0.20, "2026-03-09T09:20:00+00:00"),
    entry("r2", 2, "intake", 0.30, "2026-03-10T08:00:00+00:00", risk="medium"),
    entry("r2", 2, "implement", 2.00, "2026-03-10T08:10:00+00:00", ok=False, cap=3.0),
]

ISSUES = [
    {
        "number": 1,
        "title": "Prima",
        "state": "OPEN",
        "url": "u1",
        "updatedAt": "2026-03-09",
        "labels": ["factory:pr-open", "risk:low"],
    },
    {
        "number": 2,
        "title": "<script>alert(1)</script>",
        "state": "OPEN",
        "url": "u2",
        "updatedAt": "2026-03-10",
        "labels": ["factory:in-progress", "factory:ready"],
    },
    {
        "number": 3,
        "title": "Chiusa",
        "state": "CLOSED",
        "url": "u3",
        "updatedAt": "2026-03-08",
        "labels": ["factory:pr-open"],
    },
    {
        "number": 4,
        "title": "Fuori factory",
        "state": "OPEN",
        "url": "u4",
        "updatedAt": "2026-03-08",
        "labels": ["bug"],
    },
]


@pytest.fixture
def snap(tmp_path):
    return dashboard.collect(tmp_path, Config.load(), ENTRIES, ISSUES, now=NOW)


def test_runs_are_grouped_and_sorted_newest_first(snap):
    assert [r.run_id for r in snap.runs] == ["r2", "r1"]
    r1 = snap.runs[1]
    assert r1.cost == pytest.approx(1.80)
    assert r1.risk == "low"  # risk of the last stage, not the intake default
    assert r1.minutes == pytest.approx(3.0)
    assert r1.tokens == (3000, 300)
    assert snap.runs[0].failed and not r1.failed


def test_stage_stats_follow_pipeline_order(snap):
    assert [s.name for s in snap.stages] == ["intake", "implement", "review"]
    impl = snap.stages[1]
    assert impl.n == 2
    assert impl.avg == pytest.approx(1.75)
    assert impl.max == pytest.approx(2.0)
    assert impl.avg_cap_use == pytest.approx((1.5 / 3 + 2.0 / 3) / 2)
    assert impl.errors == 1


def test_daily_totals_cover_the_window_with_zeros(snap):
    assert len(snap.by_day) == 14
    assert snap.by_day[-1] == ("2026-03-10", pytest.approx(2.30))
    assert snap.by_day[-2] == ("2026-03-09", pytest.approx(1.80))
    assert snap.by_day[0][1] == 0.0
    assert snap.spent_today == pytest.approx(2.30)
    assert snap.remaining_today == pytest.approx(snap.daily_budget - 2.30)


def test_board_column_priority():
    assert dashboard.column_of(ISSUES[0]) == "factory:pr-open"
    assert dashboard.column_of(ISSUES[1]) == "factory:in-progress"
    assert dashboard.column_of(ISSUES[2]) == "closed"
    assert dashboard.column_of(ISSUES[3]) == "waiting"  # open, no factory label yet
    closed_other = {**ISSUES[3], "state": "CLOSED"}
    assert dashboard.column_of(closed_other) is None


def test_html_escapes_issue_titles_and_shows_data(snap):
    page = dashboard.render_html(snap, refresh_seconds=30)
    assert "<script>alert(1)</script>" not in page
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page
    assert "R=30;" in page  # auto-refresh by script, keeps open <details> open
    assert "r2" in page
    board = page.split('<div class="board">')[1]
    assert board.index("<span>Waiting</span>") < board.index("<span>Ready</span>")
    waiting = board.split("<span>Waiting</span>")[1].split('<div class="col')[0]
    assert "Fuori factory" in waiting
    assert "chip err" in page  # failed stage is highlighted


def test_issue_card_opens_on_runs_and_stage_details(snap):
    page = dashboard.render_html(snap)
    assert '<details class="card" id="issue-2">' in page
    assert '<details class="run" id="run-r2">' in page
    assert '<details class="stage err" id="stage-r2-1">' in page
    assert '<dd class="err">boom</dd>' in page
    assert "2.00 / 3.00 USD · 67% of cap" in page  # implement of run r2
    assert 'href="#run-r1">details</a>' in page
    assert '<details class="card" id="issue-3">' in page  # closed issue, no runs
    assert "No runs in the ledger" in page


def test_phase_status_marks_ok_error_live_and_todo(snap):
    r1, r2 = snap.runs[1], snap.runs[0]
    assert [c for _, c, _ in dashboard.phase_status(r1)] == ["ok", "ok", "todo", "ok", "todo"]
    assert [c for _, c, _ in dashboard.phase_status(r2)] == ["ok", "err", "todo", "todo", "todo"]
    live = [c for _, c, _ in dashboard.phase_status(r2, live=True)]
    assert live == ["ok", "err", "todo", "live", "todo"]  # fix is optional, review is next
    assert [c for _, c, _ in dashboard.phase_status(None, live=True)][0] == "live"


def test_board_falls_back_to_ledger_issues_without_github(tmp_path):
    snap = dashboard.collect(tmp_path, Config.load(), ENTRIES, None, "gh missing", now=NOW)
    page = dashboard.render_html(snap)
    assert "From the ledger" in page
    assert '<details class="card" id="issue-1">' in page
    assert '<details class="card" id="issue-2">' in page


JOURNAL = """# Journal

| # | Time (UTC) | Task | Detail |
|---|---|---|---|
| 1 | 2026-03-01 09:00 | Install Node.js | Installed Node 22 in `~/.local/node`. |
| 2 | 2026-03-01 09:05 | Plan the issues | Split MISSION.md into 7 issues. |
| 3 | 2026-03-01 09:06 | Create issue #1 | Opened "Backend: notes" with a \\| pipe. |
| 4 | 2026-03-01 09:07 | Start issue #1 | Launched make factory-run ISSUE=1. |
| 5 | 2026-03-01 09:20 | Check PR #8 | Read the diff <script>x</script>. |
| 6 | 2026-03-01 09:21 | Merge PR #8 | Squash-merged PR #8. |
| 7 | 2026-03-01 09:30 | Factory run #2 failed | Gates failed twice. |
not a row | 8 | x | y | z |
"""


def test_parse_journal_reads_rows_and_escaped_pipes():
    entries = dashboard.parse_journal(JOURNAL)
    assert [e.number for e in entries] == [1, 2, 3, 4, 5, 6, 7]
    assert entries[2].detail == 'Opened "Backend: notes" with a | pipe.'
    assert entries[0].time == "2026-03-01 09:00"


def test_journal_kind_by_task():
    kinds = [e.kind for e in dashboard.parse_journal(JOURNAL)]
    assert kinds == ["setup", "plan", "issue", "run", "review", "merge", "problem"]
    assert dashboard.journal_kind("Something else") == "other"


def test_journal_section_shows_last_five_and_full_list(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "JOURNAL.md").write_text(JOURNAL, encoding="utf-8")
    snap = dashboard.collect(tmp_path, Config.load(), [], None, now=NOW)
    page = dashboard.render_html(snap)
    timeline = page.split('<ol class="timeline">')[1].split("</ol>")[0]
    assert timeline.count("<li ") == 5
    assert timeline.index("Factory run #2 failed") < timeline.index("Create issue #1")
    # 7 entries: only the newest 5 (#7..#3) are in the timeline
    assert "Install Node.js" not in timeline and "Plan the issues" not in timeline
    assert "Show the full journal (7 entries)" in page
    assert page.count('class="kindcell') == 7
    assert '<span class="kind k-problem">' in page
    assert "&lt;script&gt;x&lt;/script&gt;" in page and "<script>x</script>" not in page
    assert "<code>~/.local/node</code>" in page


def test_journal_missing_shows_hint(tmp_path):
    snap = dashboard.collect(tmp_path, Config.load(), [], None, now=NOW)
    assert "No journal yet" in dashboard.render_html(snap)


def _usage_file(tmp_path, captured, limits):
    path = tmp_path / "usage.json"
    path.write_text(json.dumps({"captured_at": captured, "rate_limits": limits}))
    return path


def test_plan_usage_tile_shows_windows_and_age(tmp_path):
    reset = int(datetime(2026, 3, 10, 15, 0, tzinfo=UTC).timestamp())
    path = _usage_file(
        tmp_path,
        "2026-03-10T11:50:00+00:00",
        {
            "five_hour": {"used_percentage": 23.5, "resets_at": reset},
            "seven_day": {"used_percentage": 41.2, "resets_at": reset + 86400},
        },
    )
    usage = dashboard.read_plan_usage(path)
    assert [(w.label, w.used) for w in usage.windows] == [
        ("Session (5h)", 23.5),
        ("Week (7d)", 41.2),
    ]
    snap = dashboard.collect(tmp_path, Config.load(), [], None, now=NOW, plan_usage=usage)
    page = dashboard.render_html(snap)
    assert "Claude plan usage" in page
    assert "<b>24%</b>" in page and "<b>41%</b>" in page
    assert "resets 10 Mar 15:00 UTC" in page
    assert "(10 min ago)" in page and "stale" not in page.split("Claude plan usage")[1][:2000]


def test_plan_usage_stale_and_expired_window(tmp_path):
    past = int(datetime(2026, 3, 10, 11, 0, tzinfo=UTC).timestamp())
    path = _usage_file(
        tmp_path,
        "2026-03-10T10:00:00+00:00",
        {"five_hour": {"used_percentage": 90, "resets_at": past}},
    )
    snap = dashboard.collect(
        tmp_path, Config.load(), [], None, now=NOW, plan_usage=dashboard.read_plan_usage(path)
    )
    tile = dashboard.render_html(snap).split("Claude plan usage")[1].split("</section>")[0]
    assert "<b>reset</b>" in tile and "90%" not in tile
    assert "stale: open Claude Code to refresh" in tile


def test_plan_usage_missing_or_broken(tmp_path):
    assert dashboard.read_plan_usage(tmp_path / "nope.json") is None
    (tmp_path / "bad.json").write_text("{not json")
    assert dashboard.read_plan_usage(tmp_path / "bad.json") is None
    snap = dashboard.collect(tmp_path, Config.load(), [], None, now=NOW)
    assert "No reading yet" in dashboard.render_html(snap)


def test_usage_capture_script_saves_only_rate_limits(tmp_path):
    import subprocess
    import sys

    script = Path(__file__).resolve().parents[2] / "scripts" / "usage_capture.py"
    out = tmp_path / "snap.json"
    payload = {
        "session_id": "secret-session",
        "cwd": "/home/x",
        "model": {"display_name": "Opus"},
        "rate_limits": {
            "five_hour": {"used_percentage": 23.5, "resets_at": 1},
            "seven_day": {"used_percentage": 41.2, "resets_at": 2},
        },
    }
    res = subprocess.run(
        [sys.executable, str(script)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env={"CLAUDE_USAGE_SNAPSHOT": str(out), "PATH": "/usr/bin:/bin"},
        check=True,
    )
    assert res.stdout.strip() == "Opus | 5h 24% · 7d 41%"
    saved = json.loads(out.read_text())
    assert set(saved) == {"captured_at", "rate_limits"}
    assert "secret-session" not in out.read_text()
    # no rate limits (API key user, first render): prints a line, writes nothing new
    out.unlink()
    res = subprocess.run(
        [sys.executable, str(script)],
        input="{}",
        capture_output=True,
        text=True,
        env={"CLAUDE_USAGE_SNAPSHOT": str(out), "PATH": "/usr/bin:/bin"},
        check=True,
    )
    assert res.stdout.strip() == "usage n/a" and not out.exists()


def test_try_app_section_shows_links_commands_and_status(tmp_path):
    web, api = dashboard.app_endpoints()
    snap = dashboard.collect(
        tmp_path, Config.load(), [], None, now=NOW, app_status=[(web, True), (api, False)]
    )
    section = dashboard.render_html(snap).split("<h2>Try the app</h2>")[1].split("</section>")[0]
    assert 'href="http://localhost:5173"' in section
    assert 'href="http://localhost:8000/docs"' in section
    assert section.index("● running") < section.index("○ not running")
    assert "<code>make dev-backend</code>" in section and "<code>make gates</code>" in section


def test_app_ports_come_from_config(tmp_path):
    # Whatever ports the project chose: a new project changes them in its factory.toml.
    text = Config.load().path.read_text()
    text, web_lines = re.subn(r"(?m)^frontend_port = \d+$", "frontend_port = 5174", text)
    text, api_lines = re.subn(r"(?m)^backend_port = \d+$", "backend_port = 8001", text)
    assert (web_lines, api_lines) == (1, 1)
    cfg_path = tmp_path / "factory.toml"
    cfg_path.write_text(text)
    cfg = Config.load(cfg_path)
    assert (cfg.frontend_port, cfg.backend_port) == (5174, 8001)
    web, api = dashboard.app_endpoints(cfg.frontend_port, cfg.backend_port)
    assert (web.url, web.probe) == ("http://localhost:5174", "http://localhost:5174")
    assert (api.url, api.probe) == (
        "http://localhost:8001/docs",
        "http://localhost:8001/api/health",
    )


def test_app_ports_default_when_section_missing():
    cfg = Config(raw={}, path=Path("x"))
    assert (cfg.frontend_port, cfg.backend_port) == (5173, 8000)


def test_probe_url_up_and_down():
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Ok(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Ok)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        assert dashboard.probe_url(f"http://127.0.0.1:{server.server_port}/")
    finally:
        server.shutdown()
        server.server_close()
    assert not dashboard.probe_url(f"http://127.0.0.1:{server.server_port}/", timeout=0.2)


def test_running_lock_is_reported(tmp_path):
    (tmp_path / ".factory").mkdir()
    (tmp_path / ".factory" / "run.lock").write_text("4242")
    snap = dashboard.collect(tmp_path, Config.load(), [], None, "gh missing", now=NOW)
    page = dashboard.render_html(snap)
    assert "pid 4242" in page
    assert "Issue status not available: gh missing" in page
    assert "Empty ledger" in page


def test_write_without_github_creates_the_file(tmp_path):
    out = dashboard.write(tmp_path, Config.load(), use_github=False)
    assert out == tmp_path / ".factory" / "dashboard.html"
    assert out.read_text(encoding="utf-8").startswith("<!doctype html>")


def test_fetch_issues_through_gh(tmp_path, monkeypatch):
    state = tmp_path / "gh.json"
    state.write_text(json.dumps({"issues": {"7": {"title": "T", "labels": ["factory:ready"]}}}))
    monkeypatch.setenv("FAKE_GH_STATE", str(state))
    monkeypatch.setenv("FACTORY_GH_BIN", str(FAKES / "gh"))
    issues, err = dashboard.fetch_issues(tmp_path)
    assert err == ""
    assert issues == [
        {
            "number": 7,
            "title": "T",
            "state": "OPEN",
            "url": "https://github.com/fake/repo/issues/7",
            "updatedAt": "2026-01-01T00:00:00Z",
            "labels": ["factory:ready"],
        }
    ]


def test_fetch_issues_reports_missing_gh(tmp_path, monkeypatch):
    monkeypatch.setenv("FACTORY_GH_BIN", str(tmp_path / "no-such-gh"))
    issues, err = dashboard.fetch_issues(tmp_path)
    assert issues is None and err
