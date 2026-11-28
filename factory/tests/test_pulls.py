"""Pull requests kept in line with main and merged in order: no network, GitHub is scripted."""

import json
from pathlib import Path

from factory import __main__ as factory_main
from factory import pulls
from factory.dispatcher import STATE_LABELS
from factory.runner import FactoryError, GitHub

FAKES = Path(__file__).parent / "fakes"


class Hub:
    """A scripted GitHub: each pull request goes through the states listed for it, one per
    look, and stays on the last one."""

    def __init__(self, prs: dict[int, dict]) -> None:
        self.prs = prs
        self.calls: list[tuple] = []

    def open_prs(self) -> list[dict]:
        return [
            {
                "number": n,
                "title": f"pr {n}",
                "headRefName": p["head"],
                "mergeStateStatus": p["states"][0],
                "labels": p.get("labels", []),
                "comments": p.get("comments", []),
            }
            for n, p in sorted(self.prs.items())
            if p.get("state", "OPEN") == "OPEN"
        ]

    def pr(self, number: int) -> dict:
        p = self.prs[number]
        state = p["states"].pop(0) if len(p["states"]) > 1 else p["states"][0]
        # The branch gets its new commit when GitHub stops answering BEHIND after an update.
        if p.get("asked") and state != "BEHIND":
            p["oid"] = "new"
        return {
            "number": number,
            "state": p.get("state", "OPEN"),
            "headRefName": p["head"],
            "headRefOid": p.get("oid", "old"),
            "mergeStateStatus": state,
        }

    def update_branch(self, number: int) -> None:
        self.prs[number]["asked"] = True
        self.calls.append(("update", number))

    def checks(self, commit: str) -> dict[str, str]:
        self.calls.append(("checks", commit))
        return dict(self.checks_by_commit.get(commit, {}))

    checks_by_commit: dict[str, dict[str, str]] = {}

    def merge_pr(self, number: int) -> None:
        self.prs[number]["state"] = "MERGED"
        self.calls.append(("merge", number))

    def pr_comment(self, number: int, body: str) -> None:
        self.calls.append(("comment", number, body))

    def pr_add_label(self, number: int, label: str) -> None:
        self.calls.append(("label", number, label))

    def set_state(self, number: int, add: list[str], remove: list[str]) -> None:
        self.calls.append(("state", number, add, remove))


class HubWithoutTheLabel(Hub):
    """A repository whose labels were created before factory:done existed."""

    def set_state(self, number: int, add: list[str], remove: list[str]) -> None:
        raise FactoryError("'factory:done' not found")


DONE = ("state", 4, ["factory:done"], ["factory:pr-open", "factory:needs-human"])


def quiet(*_: object) -> None:
    return None


def sync(hub: Hub) -> dict[str, list[int]]:
    return pulls.sync(hub, quiet, sleep=quiet)


def merge(hub: Hub, numbers: list[int], lines: list[str] | None = None, timeout: float = 600):
    log = quiet if lines is None else lines.append
    return pulls.merge(hub, numbers, log=log, sleep=quiet, timeout=timeout)


# --- sync ---------------------------------------------------------------------------------


def test_sync_updates_only_the_factory_pull_requests_that_are_behind():
    hub = Hub(
        {
            1: {"head": "factory/issue-1", "states": ["BEHIND"]},
            2: {"head": "factory/issue-2", "states": ["CLEAN"]},
            3: {"head": "feat/by-a-person", "states": ["BEHIND"]},
            4: {"head": "dependabot/npm/x", "states": ["BEHIND"]},
        }
    )
    assert sync(hub) == {"updated": [1], "conflict": [], "unknown": []}
    assert hub.calls == [("update", 1)]


def test_sync_waits_for_the_state_github_has_not_worked_out_yet():
    # Right after a merge every other pull request answers UNKNOWN for a few seconds.
    hub = Hub({9: {"head": "factory/issue-4", "states": ["UNKNOWN", "UNKNOWN", "BEHIND"]}})
    assert sync(hub) == {"updated": [9], "conflict": [], "unknown": []}
    assert hub.calls == [("update", 9)]


def test_sync_says_which_pull_requests_it_could_not_read():
    hub = Hub({9: {"head": "factory/issue-4", "states": ["UNKNOWN"]}})
    lines: list[str] = []
    done = pulls.sync(hub, lines.append, sleep=quiet, settle=30)
    assert done == {"updated": [], "conflict": [], "unknown": [9]}
    assert hub.calls == [] and "rilancia" in lines[-1]


def test_sync_never_merges():
    hub = Hub({1: {"head": "factory/issue-1", "states": ["CLEAN"]}})
    pulls.sync(hub, quiet)
    assert hub.calls == []


def test_sync_hands_a_conflict_to_a_person_once():
    hub = Hub({1: {"head": "factory/issue-1", "states": ["DIRTY"]}})
    assert sync(hub) == {"updated": [], "conflict": [1], "unknown": []}
    assert hub.calls[0] == ("label", 1, "factory:needs-human")
    assert hub.calls[1][:2] == ("comment", 1)
    assert hub.calls[1][2].startswith(pulls.CONFLICT_MARK)
    assert "factory:ready" in hub.calls[1][2]

    told = Hub(
        {
            1: {
                "head": "factory/issue-1",
                "states": ["DIRTY"],
                "labels": ["factory:needs-human"],
                "comments": [pulls.CONFLICT_TEXT],
            }
        }
    )
    assert sync(told) == {"updated": [], "conflict": [1], "unknown": []}
    assert told.calls == []


def test_sync_does_not_repeat_a_label_the_pull_request_already_has():
    hub = Hub(
        {1: {"head": "factory/issue-1", "states": ["DIRTY"], "labels": ["factory:needs-human"]}}
    )
    pulls.sync(hub, quiet)
    assert [c[0] for c in hub.calls] == ["comment"]


# --- merge --------------------------------------------------------------------------------


def test_a_clean_pull_request_is_merged_at_once():
    hub = Hub({7: {"head": "dependabot/x", "states": ["CLEAN"]}})
    assert merge(hub, [7]) == 0
    assert hub.calls == [("merge", 7)]


def test_a_pull_request_behind_main_is_updated_once_then_merged_when_green():
    # GitHub keeps answering BEHIND while it prepares the new commit, then the checks of the
    # new commit do not exist yet, then they run, then the pull request is clean.
    hub = Hub(
        {7: {"head": "dependabot/x", "states": ["BEHIND", "BEHIND", "BLOCKED", "BLOCKED", "CLEAN"]}}
    )
    hub.checks_by_commit = {"new": {"backend": "running"}}
    assert merge(hub, [7]) == 0
    assert [c for c in hub.calls if c[0] != "checks"] == [("update", 7), ("merge", 7)]
    assert ("checks", "new") in hub.calls and ("checks", "old") not in hub.calls


def test_the_state_unknown_right_after_another_merge_is_waited_out():
    hub = Hub({7: {"head": "dependabot/x", "states": ["UNKNOWN", "UNKNOWN", "BEHIND", "CLEAN"]}})
    assert merge(hub, [7]) == 0
    assert hub.calls == [("update", 7), ("merge", 7)]


def test_a_failed_check_stops_the_merge_and_the_pull_requests_after_it():
    hub = Hub(
        {
            7: {"head": "dependabot/x", "states": ["BLOCKED"]},
            8: {"head": "dependabot/y", "states": ["CLEAN"]},
        }
    )
    hub.checks_by_commit = {"old": {"backend": "success", "ui": "failure"}}
    lines: list[str] = []
    assert merge(hub, [7, 8], lines) == 1
    assert ("merge", 8) not in hub.calls
    assert "controlli non verdi: ui" in lines[-1] and "#7, #8" in lines[-1]


def test_a_conflict_stops_the_merge():
    hub = Hub({7: {"head": "dependabot/x", "states": ["DIRTY"]}})
    lines: list[str] = []
    assert merge(hub, [7], lines) == 1
    assert "conflitto con main" in lines[-1]
    assert hub.calls == []


def test_checks_that_never_end_stop_the_merge_after_the_timeout():
    hub = Hub({7: {"head": "dependabot/x", "states": ["BLOCKED"]}})
    hub.checks_by_commit = {"old": {"backend": "running"}}
    lines: list[str] = []
    assert merge(hub, [7], lines, timeout=30) == 1
    assert "ancora nello stato BLOCKED" in lines[-1]
    assert ("merge", 7) not in hub.calls


def test_a_pull_request_already_merged_is_skipped_and_the_next_ones_go_on():
    hub = Hub(
        {
            7: {"head": "dependabot/x", "states": ["CLEAN"], "state": "MERGED"},
            8: {"head": "dependabot/y", "states": ["CLEAN"]},
        }
    )
    lines: list[str] = []
    assert merge(hub, [7, 8], lines) == 0
    assert lines == ["PR #7: era già unita", "PR #8: unita"]
    assert hub.calls == [("merge", 8)]


def test_a_pull_request_closed_without_a_merge_stops_the_others():
    hub = Hub(
        {
            7: {"head": "dependabot/x", "states": ["CLEAN"], "state": "CLOSED"},
            8: {"head": "dependabot/y", "states": ["CLEAN"]},
        }
    )
    lines: list[str] = []
    assert merge(hub, [7, 8], lines) == 1
    assert "chiusa senza essere stata unita" in lines[-1]
    assert "non unite: #7, #8" in lines[-1]
    assert hub.calls == []


def test_merging_a_pull_request_of_the_factory_marks_its_issue_done():
    hub = Hub({9: {"head": "factory/issue-4", "states": ["CLEAN"]}})
    assert merge(hub, [9]) == 0
    assert hub.calls == [("merge", 9), DONE]
    assert pulls.DONE_LABEL in STATE_LABELS


def test_a_pull_request_of_the_factory_merged_elsewhere_gets_its_issue_marked_done():
    # Merged from the GitHub page: running merge-prs on it afterwards puts the label.
    hub = Hub({9: {"head": "factory/issue-4", "states": ["CLEAN"], "state": "MERGED"}})
    assert merge(hub, [9]) == 0
    assert hub.calls == [DONE]


def test_a_repository_without_the_done_label_still_merges_and_says_what_to_run():
    hub = HubWithoutTheLabel({9: {"head": "factory/issue-4", "states": ["CLEAN"]}})
    lines: list[str] = []
    assert merge(hub, [9], lines) == 0
    assert hub.calls == [("merge", 9)]
    assert "make labels" in lines[-1] and "#4" in lines[-1]


def test_without_numbers_only_the_dependabot_pull_requests_are_merged_in_order():
    hub = Hub(
        {
            9: {"head": "dependabot/b", "states": ["CLEAN"]},
            3: {"head": "dependabot/a", "states": ["CLEAN"]},
            5: {"head": "factory/issue-5", "states": ["CLEAN"]},
            6: {"head": "feat/by-a-person", "states": ["CLEAN"]},
        }
    )
    assert merge(hub, []) == 0
    assert hub.calls == [("merge", 3), ("merge", 9)]


def test_without_numbers_and_without_dependabot_pull_requests_nothing_happens():
    hub = Hub({5: {"head": "factory/issue-5", "states": ["CLEAN"]}})
    lines: list[str] = []
    assert merge(hub, [], lines) == 0
    assert hub.calls == [] and "Nessuna PR di Dependabot" in lines[0]


# --- the gh commands behind it --------------------------------------------------------------


def fake_github(tmp_path, monkeypatch, prs: list[dict], checks: dict | None = None):
    state = tmp_path / "gh.json"
    state.write_text(json.dumps({"issues": {}, "prs": prs, "checks": checks or {}}))
    monkeypatch.setenv("FACTORY_GH_BIN", str(FAKES / "gh"))
    monkeypatch.setenv("FAKE_GH_STATE", str(state))
    return GitHub(tmp_path), state


def test_sync_through_the_gh_command_line(tmp_path, monkeypatch):
    gh, state = fake_github(
        tmp_path,
        monkeypatch,
        [
            {"head": "factory/issue-1", "title": "one", "merge_state": "BEHIND"},
            {"head": "factory/issue-2", "title": "two", "merge_state": "DIRTY"},
        ],
    )
    assert pulls.sync(gh, quiet) == {"updated": [1], "conflict": [2], "unknown": []}
    st = json.loads(state.read_text())
    assert st["updated"] == ["1"]
    assert st["pr_labels"] == {"2": ["factory:needs-human"]}
    assert st["pr_comments"]["2"][0].startswith(pulls.CONFLICT_MARK)


def test_merge_through_the_gh_command_line(tmp_path, monkeypatch):
    gh, state = fake_github(
        tmp_path,
        monkeypatch,
        [
            {"head": "dependabot/a", "title": "a", "merge_state": "CLEAN"},
            {"head": "dependabot/b", "title": "b", "merge_state": "BLOCKED"},
        ],
        {"backend": "success", "ui": "failure"},
    )
    assert gh.checks("abc") == {"backend": "success", "ui": "failure"}
    assert pulls.merge(gh, [], quiet, quiet) == 1
    assert json.loads(state.read_text())["merged"] == ["1"]


def test_the_done_label_through_the_gh_command_line(tmp_path, monkeypatch):
    gh, state = fake_github(
        tmp_path,
        monkeypatch,
        [{"head": "factory/issue-4", "title": "four", "merge_state": "CLEAN"}],
    )
    st = json.loads(state.read_text())
    st["issues"] = {"4": {"title": "t", "body": "b", "labels": ["factory:pr-open", "risk:low"]}}
    state.write_text(json.dumps(st))
    assert pulls.merge(gh, [1], quiet, quiet) == 0
    after = json.loads(state.read_text())
    assert after["merged"] == ["1"]
    assert after["issues"]["4"]["labels"] == ["risk:low", "factory:done"]


def test_the_command_line_has_sync_and_merge(tmp_path, monkeypatch, capsys):
    _, state = fake_github(
        tmp_path,
        monkeypatch,
        [
            {"head": "factory/issue-1", "title": "one", "merge_state": "BEHIND"},
            {"head": "dependabot/a", "title": "a", "merge_state": "CLEAN"},
        ],
    )
    monkeypatch.setattr(factory_main, "repo_root", lambda: tmp_path)
    assert factory_main.main(["sync"]) == 0
    assert "PR riallineate: 1, in conflitto: 0" in capsys.readouterr().out
    assert factory_main.main(["merge-prs", "2"]) == 0
    assert json.loads(state.read_text())["merged"] == ["2"]
