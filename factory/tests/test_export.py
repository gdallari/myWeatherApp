"""Export of the registers: only what is new, chained, and a changed past is reported."""

import json
import re
from datetime import UTC, datetime
from pathlib import Path

import pytest

from factory import __main__ as factory_main
from factory import export
from factory.config import Config

WHEN = datetime(2026, 11, 22, 7, 0, 0, tzinfo=UTC)


@pytest.fixture
def state(tmp_path: Path) -> Path:
    folder = tmp_path / ".factory"
    folder.mkdir()
    (folder / "ledger.jsonl").write_text('{"issue": 1, "cost_usd": 0.5}\n')
    (folder / "runs.jsonl").write_text('{"issue": 1, "outcome": "factory:pr-open"}\n')
    return folder


@pytest.fixture
def target(tmp_path: Path) -> Path:
    return tmp_path / "shared"


@pytest.fixture
def no_destination(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The project's configuration with no destination set, whatever its factory.toml says:
    a test must never write into the folder a project really exports to."""
    text, lines = re.subn(
        r'(?m)^export_dir = ".*"$', 'export_dir = ""', Config.load().path.read_text()
    )
    assert lines == 1
    path = tmp_path / "factory.toml"
    path.write_text(text)
    monkeypatch.setenv("FACTORY_CONFIG", str(path))
    monkeypatch.delenv("FACTORY_EXPORT_DIR", raising=False)


def append(state: Path, name: str, line: str) -> None:
    with (state / name).open("a") as fh:
        fh.write(line + "\n")


def chain(target: Path) -> Path:
    return target / export.machine()


def two_exports(state: Path, target: Path) -> list[Path]:
    export.export(state, target, WHEN)
    append(state, "ledger.jsonl", '{"issue": 2, "cost_usd": 0.7}')
    export.export(state, target, WHEN)
    return export.folders(chain(target))


def test_first_export_copies_the_registers_with_a_manifest(state: Path, target: Path) -> None:
    folder = export.export(state, target, WHEN)
    assert folder == chain(target) / "000001-20261122T070000Z"
    assert (folder / "ledger.jsonl").read_bytes() == (state / "ledger.jsonl").read_bytes()
    assert (folder / "gates.jsonl").read_bytes() == b""
    manifest = json.loads((folder / "manifest.json").read_text())
    assert manifest["sequence"] == 1
    assert manifest["previous_manifest_sha256"] == ""
    ledger = manifest["files"]["ledger.jsonl"]
    assert ledger["offset"] == 0
    assert ledger["lines"] == 1
    assert ledger["sha256"] == export.sha256((state / "ledger.jsonl").read_bytes())
    assert export.verify(target) == (1, [])


def test_nothing_new_writes_nothing(state: Path, target: Path) -> None:
    export.export(state, target, WHEN)
    assert export.export(state, target, WHEN) is None
    assert len(export.folders(chain(target))) == 1


def test_next_export_holds_only_the_new_lines_and_follows_the_previous(
    state: Path, target: Path
) -> None:
    first, second = two_exports(state, target)
    assert second.name.startswith("000002-")
    assert (second / "ledger.jsonl").read_text() == '{"issue": 2, "cost_usd": 0.7}\n'
    assert (second / "runs.jsonl").read_bytes() == b""
    manifest = json.loads((second / "manifest.json").read_text())
    assert manifest["previous_manifest_sha256"] == export.sha256(
        (first / "manifest.json").read_bytes()
    )
    whole = (state / "ledger.jsonl").read_bytes()
    assert manifest["files"]["ledger.jsonl"]["total_sha256"] == export.sha256(whole)
    assert export.verify(target) == (2, [])


def test_a_line_still_being_written_waits_for_the_next_export(state: Path, target: Path) -> None:
    with (state / "ledger.jsonl").open("a") as fh:
        fh.write('{"issue": 2, "cost')
    folder = export.export(state, target, WHEN)
    assert folder is not None
    assert (folder / "ledger.jsonl").read_text() == '{"issue": 1, "cost_usd": 0.5}\n'


def test_a_rewritten_local_register_stops_the_export(state: Path, target: Path) -> None:
    export.export(state, target, WHEN)
    (state / "ledger.jsonl").write_text('{"issue": 1, "cost_usd": 0.1}\n{"issue": 2}\n')
    with pytest.raises(export.ExportError, match=r"ledger\.jsonl: the local register no longer"):
        export.export(state, target, WHEN)
    assert len(export.folders(chain(target))) == 1


def test_a_changed_segment_is_reported(state: Path, target: Path) -> None:
    first, _ = two_exports(state, target)
    (first / "ledger.jsonl").write_text('{"issue": 1, "cost_usd": 0.0}\n')
    count, found = export.verify(target)
    assert count == 2
    assert f"{export.machine()}/{first.name}/ledger.jsonl: missing or changed" in found


def test_a_changed_manifest_is_reported(state: Path, target: Path) -> None:
    first, second = two_exports(state, target)
    manifest = json.loads((first / "manifest.json").read_text())
    manifest["created"] = "20200101T000000Z"
    (first / "manifest.json").write_text(json.dumps(manifest))
    _, found = export.verify(target)
    assert found == [
        f"{export.machine()}/{second.name}: does not follow the previous export (manifest changed)"
    ]


def test_a_removed_export_is_reported(state: Path, target: Path) -> None:
    first, second = two_exports(state, target)
    for file in first.iterdir():
        file.unlink()
    first.rmdir()
    _, found = export.verify(target)
    assert f"{export.machine()}/{second.name}: out of sequence (expected export 1)" in found
    assert any("does not start where the previous export ended" in p for p in found)


def test_a_missing_manifest_is_reported(state: Path, target: Path) -> None:
    first, _ = two_exports(state, target)
    (first / "manifest.json").unlink()
    _, found = export.verify(target)
    assert f"{export.machine()}/{first.name}: manifest missing or unreadable" in found


def test_command_exports_then_verifies(state: Path, target: Path) -> None:
    said: list[str] = []
    assert export.main(state, str(target), check=False, log=said.append) == 0
    assert "Registri esportati in" in said[-1]
    assert export.main(state, str(target), check=False, log=said.append) == 0
    assert said[-1] == "Niente di nuovo da esportare."
    assert export.main(state, str(target), check=True, log=said.append) == 0
    assert said[-1] == "Esportazioni lette: 1, problemi: 0"


def test_command_fails_without_destination_or_with_nothing_to_check(
    state: Path, target: Path
) -> None:
    said: list[str] = []
    assert export.main(state, "", check=False, log=said.append) == 1
    assert export.main(state, str(target), check=True, log=said.append) == 1
    assert said[-1] == "Esportazioni lette: 0, problemi: 0"


def test_command_fails_on_a_changed_copy_and_on_a_rewritten_register(
    state: Path, target: Path
) -> None:
    said: list[str] = []
    first, _ = two_exports(state, target)
    (first / "runs.jsonl").write_text("changed\n")
    assert export.main(state, str(target), check=True, log=said.append) == 1
    assert said[0].startswith("  KO   ")
    (state / "runs.jsonl").write_text("rewritten\n")
    assert export.main(state, str(target), check=False, log=said.append) == 1
    assert said[-1].startswith("Esportazione fermata: runs.jsonl")


@pytest.mark.usefixtures("no_destination")
def test_destination_comes_from_the_config_and_the_environment_wins(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = Config.load()
    assert cfg.export_dir == ""
    with_dir = Config(raw={**cfg.raw, "audit": {"export_dir": "/shared/logs"}}, path=cfg.path)
    assert with_dir.export_dir == "/shared/logs"
    monkeypatch.setenv("FACTORY_EXPORT_DIR", "/mnt/audit")
    assert with_dir.export_dir == "/mnt/audit"


@pytest.mark.usefixtures("no_destination")
def test_the_command_line_exports_and_verifies(
    state: Path, target: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(factory_main, "repo_root", lambda: state.parent)
    assert factory_main.main(["export-logs"]) == 1
    assert factory_main.main(["export-logs", "--to", str(target)]) == 0
    assert factory_main.main(["export-logs", "--to", str(target), "--verify"]) == 0
    assert "Esportazioni lette: 1, problemi: 0" in capsys.readouterr().out


@pytest.mark.usefixtures("no_destination")
def test_a_drain_exports_the_registers_when_a_destination_is_set(
    state: Path, target: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(factory_main, "repo_root", lambda: state.parent)
    monkeypatch.setattr(factory_main, "cmd_drain", lambda dispatcher: 2)
    assert factory_main.main(["drain"]) == 2
    assert not target.exists()
    monkeypatch.setenv("FACTORY_EXPORT_DIR", str(target))
    assert factory_main.main(["drain"]) == 2
    assert export.verify(target) == (1, [])
