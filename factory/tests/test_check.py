"""`factory check`: what a new project must have before the first run spends anything."""

import json
import os
import subprocess
from pathlib import Path

import pytest

from factory import __main__ as factory_main
from factory.config import Config
from factory.dispatcher import RISK_LABELS, STATE_LABELS
from factory.runner import GitHub

FAKES = Path(__file__).parent / "fakes"


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A git repository that sees no identity from the machine it runs on."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", os.devnull)
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.delenv(f"GIT_{role}_NAME", raising=False)
        monkeypatch.delenv(f"GIT_{role}_EMAIL", raising=False)
    subprocess.run(["git", "init", "-q", "-b", "main", str(tmp_path)], check=True)
    subprocess.run(
        ["git", "remote", "add", "origin", "https://example.invalid/x.git"],
        cwd=tmp_path,
        check=True,
    )
    return tmp_path


def fake_github(repo: Path, monkeypatch: pytest.MonkeyPatch, **state: object) -> None:
    path = repo.parent / f"{repo.name}-gh.json"
    path.write_text(json.dumps({"issues": {}, "labels": STATE_LABELS + RISK_LABELS, **state}))
    monkeypatch.setenv("FACTORY_GH_BIN", str(FAKES / "gh"))
    monkeypatch.setenv("FAKE_GH_STATE", str(path))
    # A command that exists and prints nothing: the checks on the CLI are not what is tested.
    monkeypatch.setenv("FACTORY_CLAUDE_BIN", "true")


def set_identity(repo: Path) -> None:
    subprocess.run(["git", "config", "user.name", "t"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "t@t"], cwd=repo, check=True)


def test_a_repository_without_git_identity_is_named(repo: Path) -> None:
    assert factory_main.git_identity_missing(repo) == ["user.name", "user.email"]
    subprocess.run(["git", "config", "user.name", "t"], cwd=repo, check=True)
    assert factory_main.git_identity_missing(repo) == ["user.email"]
    set_identity(repo)
    assert factory_main.git_identity_missing(repo) == []


def test_check_fails_without_git_identity(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_github(repo, monkeypatch, protected=True)
    (repo / "MISSION.md").write_text("# Mission\n")
    assert factory_main.cmd_check(Config.load(), repo) == 1
    out = capsys.readouterr().out
    assert '  KO   git user.name impostato  -> git config user.name "..."' in out
    assert "  KO   git user.email impostato" in out
    assert "  OK   label factory presenti" in out


def test_an_unprotected_main_is_a_warning_not_a_failure(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_github(repo, monkeypatch, protected=False)
    line = factory_main.protection_line(GitHub(repo))
    assert line.startswith("  !!   main non è protetto") and "make protect-main" in line
    assert "  KO   " not in line


def test_a_protected_main_is_reported(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_github(repo, monkeypatch, protected=True)
    assert factory_main.protection_line(GitHub(repo)) == "  OK   main protetto"


def test_a_protection_that_cannot_be_read_is_said(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_github(repo, monkeypatch)  # the fake answers "not found", as GitHub does with no main
    assert "non riesco a leggere" in factory_main.protection_line(GitHub(repo))


def test_check_prints_the_protection_of_main(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_github(repo, monkeypatch, protected=False)
    set_identity(repo)
    factory_main.cmd_check(Config.load(), repo)
    out = capsys.readouterr().out
    assert "  !!   main non è protetto" in out
    assert "git user." not in out
