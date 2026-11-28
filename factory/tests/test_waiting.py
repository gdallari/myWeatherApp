"""'Waiting for you' flag: explicit requests, label-derived items and the dashboard banner."""

from datetime import UTC, datetime

from factory import dashboard, waiting
from factory.config import Config

NOW = datetime(2026, 3, 10, 12, 0, tzinfo=UTC)


def test_requests_add_list_and_clear(tmp_path):
    assert waiting.read_requests(tmp_path) == []
    a = waiting.add_request(tmp_path, "Merge PR #23", "https://x/pull/23", now=NOW)
    b = waiting.add_request(tmp_path, "Answer the scope question")
    assert (a.id, b.id) == (1, 2)
    assert [i.what for i in waiting.read_requests(tmp_path)] == [
        "Merge PR #23",
        "Answer the scope question",
    ]
    assert waiting.clear_requests(tmp_path, 1) == 1
    assert [i.id for i in waiting.read_requests(tmp_path)] == [2]
    assert waiting.clear_requests(tmp_path) == 1
    assert waiting.read_requests(tmp_path) == []


def test_broken_file_means_nothing_waiting(tmp_path):
    (tmp_path / ".factory").mkdir()
    waiting.waiting_path(tmp_path).write_text("{not json")
    assert waiting.read_requests(tmp_path) == []


def test_items_from_labels():
    issues = [
        {
            "number": 5,
            "title": "Pin",
            "state": "OPEN",
            "labels": ["factory:needs-human"],
            "url": "u5",
            "updatedAt": "2026-03-10T11:00:00Z",
        },
        {
            "number": 6,
            "title": "Board",
            "state": "OPEN",
            "labels": ["factory:pr-open", "risk:low"],
            "url": "u6",
        },
        {
            "number": 7,
            "title": "Done",
            "state": "CLOSED",
            "labels": ["factory:pr-open"],
            "url": "u7",
        },
        {
            "number": 8,
            "title": "Running",
            "state": "OPEN",
            "labels": ["factory:in-progress"],
            "url": "u8",
        },
    ]
    items = waiting.from_issues(issues)
    assert [i.what for i in items] == [
        "Answer issue #5: Pin",
        "Review and merge the PR for issue #6: Board",
    ]
    assert all(i.source == "github" for i in items)
    assert waiting.from_issues(None) == []


def test_dashboard_banner_waiting_and_clear(tmp_path):
    waiting.add_request(
        tmp_path,
        "Merge PR #23 <now>",
        "https://x/pull/23",
        now=datetime(2026, 3, 10, 11, 45, tzinfo=UTC),
    )
    snap = dashboard.collect(tmp_path, Config.load(), [], None, now=NOW)
    page = dashboard.render_html(snap)
    assert "<title>(1) Factory dashboard</title>" in page
    assert "▲ Waiting for you · 1" in page
    assert "Merge PR #23 &lt;now&gt;" in page and 'href="https://x/pull/23"' in page
    assert "asked in chat · waiting 15 min ago" in page

    waiting.clear_requests(tmp_path)
    page = dashboard.render_html(dashboard.collect(tmp_path, Config.load(), [], None, now=NOW))
    assert "<title>Factory dashboard</title>" in page
    assert "Nothing is waiting for you" in page
