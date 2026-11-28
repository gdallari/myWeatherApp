"""`factory init`: the file edits are exact and safe to repeat; a failed step does not stop."""

from pathlib import Path

import pytest

from factory import init as init_mod
from factory.config import Config
from factory.runner import FactoryError

OWNERS = """# Le regole della factory richiedono sempre la review del proprietario.
/.github/        @gdallari
/Makefile        @gdallari
/frontend/biome.json @gdallari
"""


def test_owner_is_replaced_on_every_path_and_only_once(tmp_path):
    (tmp_path / ".github").mkdir()
    path = tmp_path / ".github" / "CODEOWNERS"
    path.write_text(OWNERS)
    assert init_mod.set_owner(tmp_path, "acme-team") is True
    text = path.read_text()
    assert text.count("@acme-team") == 3 and "@gdallari" not in text
    assert text.startswith("# Le regole")  # comments are left alone
    assert init_mod.set_owner(tmp_path, "acme-team") is False


def test_ports_are_written_with_their_browser_test_ports(tmp_path):
    cfg = tmp_path / "factory.toml"
    cfg.write_text(Config.load().path.read_text())
    assert init_mod.set_ports(cfg, 5174, 8001) is True
    app = Config.load(cfg).raw["app"]
    assert (app["frontend_port"], app["backend_port"]) == (5174, 8001)
    assert (app["e2e_frontend_port"], app["e2e_backend_port"]) == (5274, 8101)
    assert init_mod.set_ports(cfg, 5174, 8001) is False


def test_ports_fail_loudly_when_a_key_is_missing(tmp_path):
    cfg = tmp_path / "factory.toml"
    cfg.write_text("[app]\nfrontend_port = 5173\n")
    with pytest.raises(FactoryError, match="backend_port"):
        init_mod.set_ports(cfg, 5174, 8001)


def test_a_failed_step_is_reported_and_the_others_still_run(tmp_path, monkeypatch):
    (tmp_path / ".github").mkdir()
    (tmp_path / ".github" / "CODEOWNERS").write_text(OWNERS)
    calls: list[list[str]] = []

    class Done:
        stdout = '{"owner": {"login": "acme-team"}}'

    def fake_run(cmd: list[str], cwd: Path | None = None) -> Done:
        calls.append(cmd)
        if cmd[-1].endswith("setup-labels.sh"):
            raise FactoryError("gh: not authenticated")
        return Done()

    monkeypatch.setattr(init_mod, "run", fake_run)
    lines: list[str] = []
    failed = init_mod.init(tmp_path, None, None, protect=True, log=lines.append)
    assert failed == 1
    assert any(line.startswith("  KO   label") and "not authenticated" in line for line in lines)
    assert any("protezione del branch: attiva" in line for line in lines)
    assert calls[-1] == ["bash", "scripts/protect-main.sh"]
    assert "@acme-team" in (tmp_path / ".github" / "CODEOWNERS").read_text()
