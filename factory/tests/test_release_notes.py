"""The factory section of the release notes: built from the merged pull requests."""

import json
import subprocess
from pathlib import Path

from factory import __main__ as factory_main
from factory import release_notes

FAKES = Path(__file__).parent / "fakes"


def factory_pr(number: int, issue: int, cost: str, commit: str, goal: str = "") -> dict:
    body = f"Closes #{issue}\n\n**Rischio:** `low` · **Run:** `ab12` · **Costo:** {cost} USD" + (
        f" · **Obiettivo:** {goal}" if goal else ""
    )
    return {
        "number": number,
        "title": f"Feature {issue} (#{issue})",
        "body": body,
        "headRefName": f"factory/issue-{issue}",
        "mergeCommit": {"oid": commit},
    }


def other_pr(number: int, commit: str, head: str = "dependabot/npm/x") -> dict:
    return {
        "number": number,
        "title": "bump x",
        "body": "",
        "headRefName": head,
        "mergeCommit": {"oid": commit},
    }


def test_the_section_lists_issue_goal_risk_and_cost_of_each_factory_pull_request():
    merged = [
        factory_pr(12, 9, "1.50", "c2", goal="2"),
        factory_pr(11, 8, "0.75", "c1"),
        other_pr(13, "c3"),
        factory_pr(5, 3, "9.00", "old"),  # merged before the previous version
    ]
    text = release_notes.section(merged, {"c1", "c2", "c3"}, "USD")
    assert text.startswith("## Software factory")
    rows = [line for line in text.splitlines() if line.startswith("| #")]
    assert rows == [
        "| #8 | #11 Feature 8 (#8) | - | low | 0.75 |",
        "| #9 | #12 Feature 9 (#9) | 2 | low | 1.50 |",
    ]
    assert "2 PR della factory su 3 unite in questa versione" in text
    assert "**2.25 USD**" in text


def test_the_cost_of_an_issue_includes_the_runs_that_opened_no_pull_request():
    retried = factory_pr(6, 2, "0.98", "c1")
    retried["body"] += " · **Tentativi precedenti:** 0.60 USD · **Obiettivo:** 1"
    text = release_notes.section([retried, factory_pr(7, 3, "1.06", "c2")], {"c1", "c2"})
    assert "| #2 | #6 Feature 2 (#2) | 1 | low | 1.58 |" in text
    assert "**2.64 USD**" in text


def test_a_version_without_factory_work_says_so():
    text = release_notes.section([other_pr(13, "c3")], {"c3"})
    assert "Nessuna PR della factory in questa versione (1 PR unite)" in text


def test_a_version_without_merged_pull_requests_has_no_section():
    assert release_notes.section([factory_pr(5, 3, "9.00", "old")], {"c1"}) == ""
    assert release_notes.section([], {"c1"}) == ""


def test_a_title_cannot_break_the_table():
    pr = factory_pr(11, 8, "0.75", "c1") | {"title": "a | b"}
    assert "| #11 a / b |" in release_notes.section([pr], {"c1"})


def sh(cwd: Path, *cmd: str) -> str:
    return subprocess.run(cmd, cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def repo_with_two_versions(tmp_path: Path) -> tuple[Path, list[str]]:
    repo = tmp_path / "repo"
    repo.mkdir()
    sh(repo, "git", "init", "-q", "-b", "main")
    sh(repo, "git", "config", "user.email", "t@t")
    sh(repo, "git", "config", "user.name", "t")
    commits = []
    for name in ("one", "two", "three"):
        (repo / name).write_text(name)
        sh(repo, "git", "add", "-A")
        sh(repo, "git", "commit", "-q", "-m", name)
        commits.append(sh(repo, "git", "rev-parse", "HEAD"))
        if name == "one":
            sh(repo, "git", "tag", "v0.1.0")
    return repo, commits


def test_only_the_commits_after_the_previous_version_count(tmp_path):
    repo, commits = repo_with_two_versions(tmp_path)
    assert release_notes.commits_since_last_version(repo) == set(commits[1:])


def test_the_first_version_counts_every_commit(tmp_path):
    repo, commits = repo_with_two_versions(tmp_path)
    sh(repo, "git", "tag", "-d", "v0.1.0")
    assert release_notes.commits_since_last_version(repo) == set(commits)


def test_the_command_line_prints_the_section(tmp_path, monkeypatch, capsys):
    repo, commits = repo_with_two_versions(tmp_path)
    state = tmp_path / "gh.json"
    state.write_text(
        json.dumps(
            {
                "issues": {},
                "merged_prs": [
                    factory_pr(11, 8, "0.75", commits[2], goal="1"),
                    factory_pr(4, 2, "3.00", commits[0]),
                ],
            }
        )
    )
    monkeypatch.setenv("FACTORY_GH_BIN", str(FAKES / "gh"))
    monkeypatch.setenv("FAKE_GH_STATE", str(state))
    monkeypatch.setattr(factory_main, "repo_root", lambda: repo)
    assert factory_main.main(["release-notes"]) == 0
    out = capsys.readouterr().out
    assert "| #8 | #11 Feature 8 (#8) | 1 | low | 0.75 |" in out
    assert "#4" not in out
    assert "1 PR della factory su 1 unite" in out and "0.75 USD equivalenti" in out
