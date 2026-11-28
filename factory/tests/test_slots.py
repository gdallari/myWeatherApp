"""Run slots: how many issues run together, and the budget each one has reserved."""

import json
import os
import re
import subprocess

import pytest

from factory import slots
from factory.config import Config
from factory.runner import FactoryError


def dead_pid() -> int:
    proc = subprocess.Popen(["true"])
    proc.wait()
    return proc.pid


def quiet(_: str) -> None:
    pass


def test_slots_are_taken_in_order_up_to_the_limit(tmp_path):
    first = slots.acquire(tmp_path, 2, issue=7, run_id="a", log=quiet)
    second = slots.acquire(tmp_path, 2, issue=8, run_id="b", log=quiet)
    assert (first.index, first.path.name) == (1, "run.lock")
    assert (second.index, second.path.name) == (2, "run-2.lock")
    with pytest.raises(FactoryError, match="un'altra esecuzione è in corso"):
        slots.acquire(tmp_path, 2, issue=9, run_id="c", log=quiet)


def test_one_slot_is_the_old_single_lock(tmp_path):
    slots.acquire(tmp_path, 1, issue=7, run_id="a", log=quiet)
    with pytest.raises(FactoryError, match="esecuzione"):
        slots.acquire(tmp_path, 1, issue=8, run_id="b", log=quiet)


def test_the_same_issue_is_never_worked_twice_at_the_same_time(tmp_path):
    slots.acquire(tmp_path, 3, issue=7, run_id="a", log=quiet)
    with pytest.raises(FactoryError, match="#7 è già in lavorazione"):
        slots.acquire(tmp_path, 3, issue=7, run_id="b", log=quiet)


def test_the_slot_of_a_dead_run_is_free_again(tmp_path):
    (tmp_path / "run.lock").write_text(f"{dead_pid()}\n" + json.dumps({"issue": 7}))
    said: list[str] = []
    slot = slots.acquire(tmp_path, 1, issue=7, run_id="a", log=said.append)
    assert slot.index == 1 and "rimosso" in said[0]
    assert slots.read(slot.path)["pid"] == os.getpid()


def test_a_slot_file_from_an_older_version_still_counts(tmp_path):
    (tmp_path / "run.lock").write_text(str(os.getpid()))  # only the pid, no data
    assert slots.read(tmp_path / "run.lock") == {"pid": os.getpid()}
    with pytest.raises(FactoryError):
        slots.acquire(tmp_path, 1, issue=7, run_id="a", log=quiet)


def test_an_unreadable_slot_is_treated_as_busy(tmp_path):
    (tmp_path / "run.lock").write_text("not a pid\n{broken json")
    info = slots.read(tmp_path / "run.lock")
    assert info == {"pid": -1} and slots.alive(info)
    (tmp_path / "run-2.lock").write_text("")
    assert slots.read(tmp_path / "run-2.lock") == {"pid": -1}
    assert slots.read(tmp_path / "run-3.lock") is None


def test_reserved_budget_of_the_other_runs_is_what_they_may_still_spend(tmp_path):
    mine = slots.acquire(tmp_path, 4, issue=7, run_id="mine", log=quiet)
    slots.write(mine, 7, "mine", 9.0)  # my own reservation never counts against me
    other = slots.acquire(tmp_path, 4, issue=8, run_id="other", log=quiet)
    slots.write(other, 8, "other", 10.0)
    gone = slots.slot_path(tmp_path, 3)
    gone.write_text(f"{dead_pid()}\n" + json.dumps({"run_id": "gone", "reserved_usd": 50.0}))
    spent = {"other": 4.0}
    assert slots.reserved_by_others(tmp_path, mine, lambda run: spent.get(run, 0.0)) == 6.0
    spent["other"] = 12.0  # a run can overshoot its reservation: never a negative number
    assert slots.reserved_by_others(tmp_path, mine, lambda run: spent.get(run, 0.0)) == 0.0


def test_each_slot_has_its_own_browser_test_ports(tmp_path):
    first = slots.Slot(1, tmp_path / "run.lock")
    third = slots.Slot(3, tmp_path / "run-3.lock")
    assert slots.port_env(first, 5273, 8100) == {
        "E2E_FRONTEND_PORT": "5273",
        "E2E_BACKEND_PORT": "8100",
    }
    assert slots.port_env(third, 5273, 8100) == {
        "E2E_FRONTEND_PORT": "5293",
        "E2E_BACKEND_PORT": "8120",
    }


def test_running_lists_every_slot_in_use(tmp_path):
    assert slots.running(tmp_path) == []
    slots.acquire(tmp_path, 2, issue=7, run_id="a", log=quiet)
    (tmp_path / "run-2.lock").write_text("4242")
    assert slots.running(tmp_path) == [f"{os.getpid()} (#7)", "4242"]


def test_max_parallel_must_be_a_positive_whole_number(tmp_path):
    text = Config.load().path.read_text()
    line = re.compile(r"(?m)^max_parallel = \d+$")
    assert len(line.findall(text)) == 1
    for bad in ("0", "-2", "1.5", "true"):
        path = tmp_path / "factory.toml"
        path.write_text(line.sub(f"max_parallel = {bad}", text))
        with pytest.raises(ValueError, match="max_parallel"):
            Config.load(path)
