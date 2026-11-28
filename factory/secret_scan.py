"""Deterministic search for credentials written in files. No LLM, no network, standard library.

Three places use it:
- the dispatcher, on the lines an issue adds (rules.diff_problems): the fix stage removes them;
- the CI job `guards`, on the lines added by every commit of a pull request (ci_guards);
- `make gates-secrets`, on every tracked file:  python3 -m factory.secret_scan

A hit names the file, the line and the kind of credential, never the value.
Known formats are matched exactly; the generic rules (a quoted value assigned to a name like
`password`, a password inside a URL) only fire on values that look random, to keep test data
and placeholders out. A real false positive is silenced by a person, by path, in
`[guards] secret_scan_exclude` of factory/factory.toml (a protected file).
"""

from __future__ import annotations

import math
import re
import subprocess
import sys
from collections.abc import Iterable
from pathlib import Path

from .config import Config

MAX_FILE_BYTES = 1_000_000

# (kind, pattern): formats whose shape is enough to tell what they are.
KNOWN: list[tuple[str, re.Pattern[str]]] = [
    ("private key", re.compile(r"-----BEGIN (?:[A-Z]+ )*PRIVATE KEY-----")),
    ("AWS access key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("GitHub token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b")),
    ("GitHub token", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{50,}\b")),
    ("Anthropic API key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{24,}")),
    ("OpenAI API key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9]{40,}\b")),
    ("Slack token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{20,}")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("Stripe live key", re.compile(r"\b[sr]k_live_[0-9A-Za-z]{20,}\b")),
]
ASSIGNED = re.compile(
    r"(?i)\b[\w.-]*(?:password|passwd|secret|token|api[_-]?key|private[_-]?key)[\w.-]*"
    r"""["']?\s*[:=]\s*["']([^"'\s]{16,})["']"""
)
URL_PASSWORD = re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s/:@\"']+:([^\s/@\"']{8,})@")
PLACEHOLDER = re.compile(r"(?i)example|changeme|placeholder|dummy|redacted|\*{3}|x{4}|[<${%]")


def entropy(value: str) -> float:
    """Bits per character: about 2-3 for words, above 3.5 for random keys."""
    counts = {c: value.count(c) for c in set(value)}
    return -sum(n / len(value) * math.log2(n / len(value)) for n in counts.values())


def looks_random(value: str) -> bool:
    return (
        not PLACEHOLDER.search(value)
        and any(c.isdigit() for c in value)
        and any(c.isalpha() for c in value)
        and entropy(value) >= 3.5
    )


def kinds(text: str) -> list[str]:
    """Kinds of credential found in one line."""
    found = [kind for kind, pattern in KNOWN if pattern.search(text)]
    if not found:
        if (m := ASSIGNED.search(text)) and looks_random(m.group(1)):
            found.append("value assigned to a secret name")
        if (m := URL_PASSWORD.search(text)) and looks_random(m.group(1)):
            found.append("password inside a URL")
    return found


def excluded(path: str, exclude: Iterable[str]) -> bool:
    return any(path == p or path.startswith(p.rstrip("/") + "/") for p in exclude)


def hits(lines: Iterable[tuple[str, str]], exclude: Iterable[str] = ()) -> list[str]:
    """'path: kind' for every (path, text) line that holds a credential. Never the value."""
    skip = list(exclude)
    out = set()
    for path, text in lines:
        if not excluded(path, skip):
            out.update(f"{path}: {kind}" for kind in kinds(text))
    return sorted(out)


def tree_hits(root: Path, exclude: Iterable[str] = ()) -> list[str]:
    """'path:line: kind' for every tracked (or new, not ignored) text file of the repository."""
    listed = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    skip = list(exclude)
    out = []
    for path in sorted(p for p in listed.split("\0") if p and not excluded(p, skip)):
        file = root / path
        if not file.is_file() or file.stat().st_size > MAX_FILE_BYTES:
            continue
        try:
            text = file.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for n, line in enumerate(text.splitlines(), 1):
            out.extend(f"{path}:{n}: {kind}" for kind in kinds(line))
    return out


def main() -> int:
    cfg = Config.load()
    found = tree_hits(cfg.path.parent.parent, cfg.secret_scan_exclude)
    for hit in found:
        print(f"::error::{hit}")
    if found:
        print(
            f"secret-scan: FAIL ({len(found)} credential(s) in the files). Remove them, revoke "
            "them where they were issued, and read them from the environment instead."
        )
        return 1
    print("secret-scan: PASS (0 credentials in the tracked files)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
