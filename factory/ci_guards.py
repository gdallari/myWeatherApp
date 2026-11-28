"""CI guard: the dispatcher's deterministic diff checks, enforced again in GitHub Actions.

Usage: python3 -m factory.ci_guards <base-ref> <head-branch>
Credentials are searched in the lines added by every commit of any pull request; the other
guards only restrict branches starting with 'factory/', human branches pass them.
"""

from __future__ import annotations

import subprocess
import sys

from . import secret_scan
from .config import Config
from .rules import added_lines, check_diff, suppression_hits


def secret_hits(base: str, exclude: list[str]) -> list[str]:
    """Credentials in the lines added by each commit of the pull request: one that a later
    commit removes is still in the history, so it counts."""
    log = subprocess.run(
        ["git", "log", "-p", "--no-color", "--format=", f"{base}..HEAD"],
        text=True,
        capture_output=True,
        check=True,
    ).stdout
    return secret_scan.hits(added_lines(log), exclude)


def main() -> int:
    base, head_branch = sys.argv[1], sys.argv[2]
    cfg = Config.load()
    if found := secret_hits(base, cfg.secret_scan_exclude):
        print("::error::Credenziali nei commit della pull request: " + "; ".join(found))
        return 1
    if not head_branch.startswith("factory/"):
        print(f"{head_branch}: branch umano, nessuna credenziale; altri guard non applicati.")
        return 0
    files = subprocess.run(
        ["git", "diff", "--name-only", f"{base}...HEAD"], text=True, capture_output=True, check=True
    ).stdout.split()
    numstat = subprocess.run(
        ["git", "diff", "--numstat", f"{base}...HEAD"], text=True, capture_output=True, check=True
    ).stdout
    lines = sum(
        int(a) + int(d)
        for a, d, *_ in (r.split("\t") for r in numstat.splitlines())
        if a.isdigit() and d.isdigit()
    )
    rewritten = subprocess.run(
        ["git", "diff", "--name-only", "--no-renames", "--diff-filter=MD", f"{base}...HEAD"],
        text=True,
        capture_output=True,
        check=True,
    ).stdout.split()
    res = check_diff(
        files,
        lines,
        cfg.protected_paths,
        cfg.sensitive_paths,
        int(cfg.limits["max_diff_lines"]),
        cfg.append_only_paths,
        rewritten,
    )
    print(f"Guard: {res.summary()} (righe diff: {lines})")
    if res.blocked:
        print("::error::La factory ha modificato file protetti o migrazioni già unite.")
        return 1
    diff = subprocess.run(
        ["git", "diff", f"{base}...HEAD"], text=True, capture_output=True, check=True
    ).stdout
    if hits := suppression_hits(diff):
        print("::error::Controlli disattivati nel diff: " + "; ".join(hits))
        return 1
    if res.needs_human:
        print("::warning::Serve revisione umana (file sensibili o diff grande).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
