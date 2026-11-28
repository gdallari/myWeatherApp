"""First setup of a project created from the template: one command, same steps every time.

Each step can be run again safely. A person runs it (it writes protected files and changes
GitHub settings); the agents never do.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path

from .config import FACTORY_DIR
from .runner import FactoryError, gh_bin, run

# The browser tests use the dev ports + this offset, so they never collide with a dev server.
E2E_OFFSET = 100


def set_owner(root: Path, owner: str) -> bool:
    """Make `owner` the code owner of every protected path. True when the file changed."""
    path = root / ".github" / "CODEOWNERS"
    old = path.read_text(encoding="utf-8")
    new = re.sub(r"^(?!#)(\S+\s+)@\S+[ \t]*$", rf"\g<1>@{owner}", old, flags=re.MULTILINE)
    if new != old:
        path.write_text(new, encoding="utf-8")
    return new != old


def set_ports(config: Path, frontend: int, backend: int) -> bool:
    """Write the app ports (and the derived browser-test ports) in factory.toml."""
    values = {
        "frontend_port": frontend,
        "backend_port": backend,
        "e2e_frontend_port": frontend + E2E_OFFSET,
        "e2e_backend_port": backend + E2E_OFFSET,
    }
    old = text = config.read_text(encoding="utf-8")
    for key, value in values.items():
        text, found = re.subn(rf"^{key}\s*=\s*\d+", f"{key} = {value}", text, flags=re.MULTILINE)
        if not found:
            raise FactoryError(f"{config}: chiave '{key}' non trovata in [app]")
    if text != old:
        config.write_text(text, encoding="utf-8")
    return text != old


def init(
    root: Path,
    frontend_port: int | None,
    backend_port: int | None,
    protect: bool,
    log: Callable[[str], None] = print,
) -> int:
    """Run every setup step; return how many failed. A failed step never stops the others."""
    failed = 0

    def step(name: str, action: Callable[[], str]) -> None:
        nonlocal failed
        try:
            log(f"  OK   {name}: {action()}")
        except (FactoryError, OSError, KeyError, ValueError) as err:
            failed += 1
            log(f"  KO   {name}: {str(err).strip().splitlines()[-1]}")

    def owner() -> str:
        out = run([gh_bin(), "repo", "view", "--json", "owner"], cwd=root).stdout
        login = str(json.loads(out)["owner"]["login"])
        return f"@{login}" + (" (aggiornato)" if set_owner(root, login) else " (già a posto)")

    def ports() -> str:
        if frontend_port is None or backend_port is None:
            return "invariate (usa --frontend-port e --backend-port per cambiarle)"
        changed = set_ports(FACTORY_DIR / "factory.toml", frontend_port, backend_port)
        state = "aggiornate" if changed else "già a posto"
        return f"{frontend_port}/{backend_port} ({state})"

    def labels() -> str:
        run(["bash", "scripts/setup-labels.sh"], cwd=root)
        return "create o aggiornate"

    def protection() -> str:
        if not protect:
            return "saltata (usa --protect per attivarla)"
        run(["bash", "scripts/protect-main.sh"], cwd=root)
        return "attiva su main"

    log("Avvio del progetto")
    step("proprietario in CODEOWNERS", owner)
    step("porte dell'app", ports)
    step("label della factory", labels)
    step("protezione del branch", protection)
    return failed
