"""Copy of the factory's registers outside this machine, where a change to the past shows.

The registers (.factory/ledger.jsonl, runs.jsonl, gates.jsonl) only grow. Each export writes,
in a new numbered folder of the destination, the lines added since the previous export and a
manifest with their SHA-256, the SHA-256 of each whole register up to there, and the SHA-256
of the previous manifest. `verify` reads the folders again and reports a segment, a manifest
or a folder that was changed, removed or put out of order.

The export refuses to continue when a local register no longer starts with what was already
exported: a register that was rewritten is for a person to look at, not something to copy.

The chain makes a change visible; it does not prevent it. That is a property of the
destination (a shared folder only the factory's account can write, a bucket with retention).
Each machine has its own chain, in a folder named after it.

    python -m factory export-logs --to DIR      export what is new
    python -m factory export-logs --to DIR --verify
"""

from __future__ import annotations

import hashlib
import json
import re
import socket
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REGISTERS = ("ledger.jsonl", "runs.jsonl", "gates.jsonl")
MANIFEST = "manifest.json"
FOLDER_NAME = re.compile(r"\d{6}-\d{8}T\d{6}Z")


class ExportError(Exception):
    """The export cannot continue without a person."""


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def machine() -> str:
    """Folder of this machine's chain: its host name, reduced to safe characters."""
    return re.sub(r"[^A-Za-z0-9._-]", "_", socket.gethostname()) or "machine"


def folders(chain: Path) -> list[Path]:
    """The exports of a chain, oldest first."""
    if not chain.is_dir():
        return []
    return sorted(p for p in chain.iterdir() if p.is_dir() and FOLDER_NAME.fullmatch(p.name))


def read_manifest(folder: Path) -> dict[str, Any]:
    loaded = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise ValueError("manifest is not an object")
    return loaded


def _segment(name: str, data: bytes, before: dict[str, Any]) -> dict[str, Any]:
    """What to export of one register, given what the previous manifest says about it."""
    offset = int(before.get("total_bytes", 0))
    if sha256(data[:offset]) != before.get("total_sha256", sha256(b"")):
        raise ExportError(
            f"{name}: the local register no longer starts with what was already exported "
            f"(first {offset} bytes). Nothing was written."
        )
    new = data[offset:]
    return {
        "offset": offset,
        "bytes": len(new),
        "lines": new.count(b"\n"),
        "sha256": sha256(new),
        "total_bytes": len(data),
        "total_sha256": sha256(data),
    }


def export(state_dir: Path, destination: Path, now: datetime | None = None) -> Path | None:
    """Write the next export of this machine's chain. Returns its folder, or None when no
    register has grown since the previous one."""
    chain = destination / machine()
    done = folders(chain)
    previous = read_manifest(done[-1]) if done else {}
    files: dict[str, dict[str, Any]] = {}
    new: dict[str, bytes] = {}
    for name in REGISTERS:
        source = state_dir / name
        data = source.read_bytes() if source.exists() else b""
        # A run may be writing right now: only whole lines are exported.
        data = data[: data.rfind(b"\n") + 1]
        files[name] = _segment(name, data, previous.get("files", {}).get(name, {}))
        new[name] = data[files[name]["offset"] :]
    if not any(new.values()):
        return None
    stamp = (now or datetime.now(UTC)).strftime("%Y%m%dT%H%M%SZ")
    folder = chain / f"{len(done) + 1:06d}-{stamp}"
    folder.mkdir(parents=True)
    for name, data in new.items():
        (folder / name).write_bytes(data)
    manifest = {
        "sequence": len(done) + 1,
        "created": stamp,
        "machine": machine(),
        "previous_manifest_sha256": sha256((done[-1] / MANIFEST).read_bytes()) if done else "",
        "files": files,
    }
    (folder / MANIFEST).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return folder


def _folder_problems(
    folder: Path, position: int, previous_hash: str, running: dict[str, bytes]
) -> list[str]:
    """Problems of one export, given the chain before it; `running` grows with its segments."""
    try:
        manifest = read_manifest(folder)
    except (OSError, ValueError):
        return [f"{folder.name}: manifest missing or unreadable"]
    found = []
    if manifest.get("sequence") != position or not folder.name.startswith(f"{position:06d}-"):
        found.append(f"{folder.name}: out of sequence (expected export {position})")
    if manifest.get("previous_manifest_sha256") != previous_hash:
        found.append(f"{folder.name}: does not follow the previous export (manifest changed)")
    for name in REGISTERS:
        entry = manifest.get("files", {}).get(name, {})
        file = folder / name
        data = file.read_bytes() if file.exists() else None
        if data is None or sha256(data) != entry.get("sha256"):
            found.append(f"{folder.name}/{name}: missing or changed")
            continue
        if entry.get("offset") != len(running[name]):
            found.append(f"{folder.name}/{name}: does not start where the previous export ended")
        running[name] += data
        if sha256(running[name]) != entry.get("total_sha256"):
            found.append(f"{folder.name}/{name}: the register up to here does not match")
    return found


def verify_chain(chain: Path) -> list[str]:
    """Problems of one machine's chain ([] = every export is as it was written)."""
    found: list[str] = []
    previous_hash = ""
    running = {name: b"" for name in REGISTERS}
    for position, folder in enumerate(folders(chain), start=1):
        found += _folder_problems(folder, position, previous_hash, running)
        manifest = folder / MANIFEST
        previous_hash = sha256(manifest.read_bytes()) if manifest.exists() else ""
    return [f"{chain.name}/{problem}" for problem in found]


def verify(destination: Path) -> tuple[int, list[str]]:
    """Every chain of the destination: how many exports were read, and their problems."""
    chains = sorted(p for p in destination.iterdir() if p.is_dir()) if destination.is_dir() else []
    count = sum(len(folders(chain)) for chain in chains)
    return count, [problem for chain in chains for problem in verify_chain(chain)]


def main(state_dir: Path, destination: str, check: bool, log: Any = print) -> int:
    if not destination:
        log("Nessuna destinazione: usa --to DIR o imposta export_dir in [audit] di factory.toml.")
        return 1
    target = Path(destination).expanduser()
    if check:
        count, found = verify(target)
        for problem in found:
            log(f"  KO   {problem}")
        log(f"Esportazioni lette: {count}, problemi: {len(found)}")
        return 1 if found or not count else 0
    try:
        folder = export(state_dir, target)
    except ExportError as err:
        log(f"Esportazione fermata: {err}")
        return 1
    log(f"Registri esportati in {folder}" if folder else "Niente di nuovo da esportare.")
    return 0
