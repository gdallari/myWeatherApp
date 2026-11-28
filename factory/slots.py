"""Run slots: how many issues are worked at the same time, and the budget each has reserved.

One file per running issue in .factory/: `run.lock` (slot 1), `run-2.lock`, ... up to
`max_parallel`. First line = pid of the dispatcher, second line = JSON with the issue and the
budget the run may still spend. A slot whose process is gone is free again.

Every read-then-write of the slots happens inside `guard()`, a file lock shared by all the
dispatcher processes of this repository: two runs can never take the same slot, work the same
issue, or both count on the same remaining budget.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .runner import FactoryError

try:  # POSIX only; elsewhere runs are simply not serialised against each other
    import fcntl
except ImportError:
    fcntl = None

# Browser tests of slot N use the configured ports + (N-1) * PORT_STEP: two runs never collide.
PORT_STEP = 10


@dataclass(frozen=True)
class Slot:
    index: int
    path: Path


def slot_path(directory: Path, index: int) -> Path:
    return directory / ("run.lock" if index == 1 else f"run-{index}.lock")


def slot_files(directory: Path) -> list[Path]:
    return sorted(directory.glob("run.lock")) + sorted(directory.glob("run-*.lock"))


@contextmanager
def guard(directory: Path) -> Iterator[None]:
    """Exclusive section across processes (and threads) for everything that touches the slots."""
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "slots.guard").open("w") as handle:
        if fcntl is not None:
            fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def read(path: Path) -> dict[str, Any] | None:
    """pid and data of a slot; None when the file is gone. A pid that cannot be read is -1."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return None
    data: dict[str, Any] = {}
    if len(lines) > 1:
        with suppress(json.JSONDecodeError):
            data = dict(json.loads(lines[1]))
    try:
        data["pid"] = int(lines[0].strip()) if lines else -1
    except ValueError:
        data["pid"] = -1
    return data


def alive(info: dict[str, Any]) -> bool:
    """True when the process of the slot still runs (or it cannot be told: stay safe)."""
    if info["pid"] <= 0:
        return True
    try:
        os.kill(info["pid"], 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def write(slot: Slot, issue: int, run_id: str, reserved_usd: float) -> None:
    data = {"issue": issue, "run_id": run_id, "reserved_usd": round(reserved_usd, 4)}
    tmp = slot.path.with_suffix(".tmp")
    tmp.write_text(f"{os.getpid()}\n{json.dumps(data)}\n", encoding="utf-8")
    tmp.replace(slot.path)


def acquire(
    directory: Path, max_parallel: int, issue: int, run_id: str, log: Callable[[str], None]
) -> Slot:
    """Take the first free slot for `issue`. Call inside `guard()`."""
    free: list[int] = []
    for index in range(1, max(1, max_parallel) + 1):
        path = slot_path(directory, index)
        info = read(path)
        if info is not None and not alive(info):
            # The run that wrote the slot died without releasing it: take it over.
            log("  lock di una run terminata: rimosso")
            path.unlink(missing_ok=True)
            info = None
        if info is None:
            free.append(index)
        elif info.get("issue") == issue:
            raise FactoryError(f"la issue #{issue} è già in lavorazione (lock {path})")
    if not free:
        raise FactoryError(
            f"un'altra esecuzione è in corso ({max(1, max_parallel)} su {max(1, max_parallel)}"
            f" posti occupati, lock in {directory}); se non è vero, cancella i file run*.lock"
        )
    slot = Slot(free[0], slot_path(directory, free[0]))
    write(slot, issue, run_id, 0.0)
    return slot


def reserved_by_others(directory: Path, mine: Slot, spent_by_run: Callable[[str], float]) -> float:
    """Budget the other running issues may still spend: what they reserved minus what they spent."""
    total = 0.0
    for path in slot_files(directory):
        info = read(path)
        if path == mine.path or info is None or not alive(info):
            continue
        reserved = float(info.get("reserved_usd", 0.0))
        total += max(0.0, reserved - spent_by_run(str(info.get("run_id", ""))))
    return round(total, 4)


def running(directory: Path) -> list[str]:
    """What the dashboard shows: pid (and issue, when known) of every slot in use."""
    out = []
    for path in slot_files(directory):
        info = read(path)
        if info is None:
            continue
        pid = "?" if info["pid"] <= 0 else str(info["pid"])
        out.append(pid + (f" (#{info['issue']})" if "issue" in info else ""))
    return out


def port_env(slot: Slot, frontend_port: int, backend_port: int) -> dict[str, str]:
    """Ports of the browser tests for this slot (the Makefile reads them from the environment)."""
    shift = (slot.index - 1) * PORT_STEP
    return {
        "E2E_FRONTEND_PORT": str(frontend_port + shift),
        "E2E_BACKEND_PORT": str(backend_port + shift),
    }
