"""scripts/schedule-factory.sh with a fake `crontab` and a fake `make`: nothing is scheduled."""

import fcntl
import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "schedule-factory.sh"
CRONTAB = """#!/usr/bin/env bash
if [ "$1" = "-l" ]; then
  [ -f "$FAKE_CRONTAB" ] || { echo "no crontab for you" >&2; exit 1; }
  cat "$FAKE_CRONTAB"
else
  cat > "$FAKE_CRONTAB"
fi
"""
MAKE = """#!/usr/bin/env bash
target="${@: -1}"
echo "$target" >> "$FAKE_MAKE_LOG"
[ "$target" != "${FAKE_MAKE_FAIL:-}" ]
"""


@pytest.fixture
def box(tmp_path):
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    script = repo / "scripts" / "schedule-factory.sh"
    shutil.copy(SCRIPT, script)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, text in (("crontab", CRONTAB), ("make", MAKE)):
        (bin_dir / name).write_text(text)
        (bin_dir / name).chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "FAKE_CRONTAB": str(tmp_path / "crontab.txt"),
        "FAKE_MAKE_LOG": str(tmp_path / "make.log"),
    }

    def call(*args: str, **extra: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", str(script), *args], env={**env, **extra}, capture_output=True, text=True
        )

    return call, repo, tmp_path


def crontab(tmp: Path) -> list[str]:
    return (tmp / "crontab.txt").read_text().splitlines()


def test_install_adds_one_line_and_keeps_the_others(box):
    call, repo, tmp = box
    (tmp / "crontab.txt").write_text("5 4 * * * backup\n")
    assert call("install").returncode == 0
    lines = crontab(tmp)
    assert lines[0] == "5 4 * * * backup"
    assert lines[1].startswith(f"0 7 * * 1-5 bash '{repo}/scripts/schedule-factory.sh' run ")
    assert len(lines) == 2
    assert (repo / ".factory" / "schedule.env").read_text().startswith("export PATH=")


def test_install_twice_replaces_the_time(box):
    call, _, tmp = box
    call("install")
    done = call("install", "30 6 * * *")
    assert done.returncode == 0 and "30 6 * * *" in done.stdout
    lines = crontab(tmp)
    assert len(lines) == 1 and lines[0].startswith("30 6 * * * bash ")


@pytest.mark.parametrize("when", ["every day", "0 7 * *", "0 7 * * 1; rm -rf /", "0 7 * * 1 x"])
def test_a_wrong_time_installs_nothing(box, when):
    call, _, tmp = box
    done = call("install", when)
    assert done.returncode == 1 and "not a cron time" in done.stderr
    assert not (tmp / "crontab.txt").exists()


def test_remove_deletes_only_its_own_line(box):
    call, repo, tmp = box
    (tmp / "crontab.txt").write_text("5 4 * * * backup\n")
    call("install")
    assert call("remove").returncode == 0
    assert crontab(tmp) == ["5 4 * * * backup"]
    assert not (repo / ".factory" / "schedule.env").exists()
    assert "not installed" in call("status").stdout


def test_run_checks_the_prerequisites_then_drains(box):
    call, repo, tmp = box
    assert call("run").returncode == 0
    assert (tmp / "make.log").read_text().split() == ["factory-check", "factory-drain"]
    log = (repo / ".factory" / "logs" / "schedule.log").read_text()
    assert " start" in log and "end exit=0" in log


def test_run_does_nothing_when_the_prerequisites_fail(box):
    call, repo, tmp = box
    assert call("run", FAKE_MAKE_FAIL="factory-check").returncode == 1
    assert (tmp / "make.log").read_text().split() == ["factory-check"]
    assert "nothing was run" in (repo / ".factory" / "logs" / "schedule.log").read_text()


def test_run_reports_a_failed_drain(box):
    call, repo, _ = box
    assert call("run", FAKE_MAKE_FAIL="factory-drain").returncode == 1
    assert "end exit=1" in (repo / ".factory" / "logs" / "schedule.log").read_text()


def test_run_is_skipped_while_the_previous_one_works(box):
    call, repo, tmp = box
    (repo / ".factory").mkdir()
    with (repo / ".factory" / "schedule.lock").open("w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        assert call("run").returncode == 0
    assert not (tmp / "make.log").exists()
    assert "skipped" in (repo / ".factory" / "logs" / "schedule.log").read_text()
