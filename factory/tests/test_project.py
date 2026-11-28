"""Tests for factory/project.py (GitHub Project mirror of the factory status)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from factory import project
from factory.project import ProjectSync, repo_of, status_of
from factory.runner import FactoryError


def _issue(
    labels: list[str], state: str = "OPEN", number: int = 7, repo: str = "app"
) -> dict[str, Any]:
    return {
        "number": number,
        "labels": labels,
        "state": state,
        "url": f"https://github.com/me/{repo}/issues/{number}",
    }


@pytest.mark.parametrize(
    ("labels", "state", "expected"),
    [
        ([], "OPEN", "Waiting"),
        (["factory:ready"], "OPEN", "Ready"),
        (["factory:in-progress", "risk:low"], "OPEN", "In progress"),
        (["factory:needs-human", "factory:pr-open"], "OPEN", "Needs a human"),
        (["factory:pr-open"], "OPEN", "PR open"),
        (["factory:rejected"], "OPEN", "Rejected"),
        (["factory:pr-open"], "CLOSED", "Done"),
        ([], "CLOSED", "Done"),
    ],
)
def test_status_matches_the_dashboard_columns(labels: list[str], state: str, expected: str) -> None:
    assert status_of(_issue(labels, state)) == expected


def test_repo_is_read_from_the_issue_url() -> None:
    assert repo_of(_issue([], repo="cassetto-fiscale")) == "cassetto-fiscale"
    assert repo_of({"url": ""}) == ""


class FakeRun:
    """Records gh calls and answers the JSON ones."""

    def __init__(self, fail_on: str = "", app_options: tuple[str, ...] = ("app",)) -> None:
        self.calls: list[list[str]] = []
        self.fail_on = fail_on
        self.app_options = app_options

    def __call__(self, cmd: list[str], cwd: Path | None = None, **_: Any) -> Any:
        self.calls.append(cmd)
        if self.fail_on and self.fail_on in cmd:
            raise FactoryError("gh failed")
        fields = [
            {
                "id": "F1",
                "name": "Status",
                "options": [{"id": f"O-{n}", "name": n} for n in project.STATUS_OPTIONS],
            },
            {
                "id": "F2",
                "name": "App",
                "options": [{"id": f"A-{n}", "name": n} for n in self.app_options],
            },
        ]
        answers = {"view": {"id": "P1"}, "field-list": {"fields": fields}, "item-add": {"id": "I9"}}
        out = next((json.dumps(v) for k, v in answers.items() if k in cmd), "")
        return type("P", (), {"stdout": out})()

    def edits(self) -> dict[str, str]:
        """field id -> option id of every item-edit call."""
        return {
            c[c.index("--field-id") + 1]: c[c.index("--single-select-option-id") + 1]
            for c in self.calls
            if "item-edit" in c
        }


def test_disabled_without_a_project_number(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeRun()
    monkeypatch.setattr(project, "run", fake)
    assert ProjectSync(Path("."), "me", 0).sync(_issue(["factory:ready"])) is None
    assert fake.calls == []


def test_sync_sets_status_and_app(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeRun()
    monkeypatch.setattr(project, "run", fake)
    sync = ProjectSync(Path("."), "me", 3)
    assert sync.sync(_issue(["factory:pr-open"])) == "PR open"
    assert fake.edits() == {"F1": "O-PR open", "F2": "A-app"}
    assert all(c[c.index("--id") + 1] == "I9" for c in fake.calls if "item-edit" in c)
    # ids are read once and reused
    sync.sync(_issue(["factory:ready"], number=8))
    assert sum("field-list" in c for c in fake.calls) == 1


def test_app_is_skipped_when_the_repository_has_no_option(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeRun(app_options=("other",))
    monkeypatch.setattr(project, "run", fake)
    assert ProjectSync(Path("."), "me", 3).sync(_issue([])) == "Waiting"
    assert fake.edits() == {"F1": "O-Waiting"}


def test_errors_are_logged_never_raised(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(project, "run", FakeRun(fail_on="item-add"))
    logs: list[str] = []
    assert ProjectSync(Path("."), "me", 3, log=logs.append).sync(_issue([])) is None
    assert "could not sync #7" in logs[0]


def test_option_inputs_keep_ids_and_quote_text() -> None:
    lit = project._option_inputs([("X1", 'a"b', "RED", "d"), (None, "new", "BLUE", "")])
    assert lit == (
        '[{id:"X1", name:"a\\"b", color:RED, description:"d"}, '
        '{name:"new", color:BLUE, description:""}]'
    )
