"""Design-system rules for the frontend (deterministic, no LLM).

The UI is built only from the shadcn/ui components in frontend/src/components/ui and from
the theme tokens in frontend/src/index.css. This check fails when application code:

  R1  uses a raw interactive element (<button>, <input>, <select>, <textarea>, <dialog>)
      instead of a component from src/components/ui;
  R2  hard-codes a colour (#hex, rgb(), hsl(), oklch()) or uses a fixed Tailwind palette
      colour (bg-red-500, text-gray-700, ...) instead of a theme token (bg-primary, ...);
  R3  adds a stylesheet other than src/index.css.

Files listed in [ui] legacy_paths of factory/factory.toml are reported but do not fail
(existing screens still to be migrated). That list is protected: only a person changes it.

Usage: python3 scripts/ui_rules.py [repo_root]      exit 1 when a rule is broken.
"""

from __future__ import annotations

import re
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

SRC = Path("frontend/src")
DESIGN_SYSTEM_DIR = SRC / "components" / "ui"
THEME_CSS = SRC / "index.css"

RAW_ELEMENT = re.compile(r"<(button|input|select|textarea|dialog)(?=[\s>/])")
COLOUR_LITERAL = re.compile(
    r"(?<![\w&])#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3,4})\b"
    r"|\b(?:rgba?|hsla?|oklch|oklab|lab|lch|hwb)\("
)
PALETTE = (
    "slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|"
    "sky|blue|indigo|violet|purple|fuchsia|pink|rose"
)
PALETTE_CLASS = re.compile(
    r"(?<![\w-])(?:[a-z0-9-]+:)*(?:bg|text|border|ring|outline|fill|stroke|from|via|to|"
    r"decoration|divide|placeholder|caret|accent|shadow)-(?:" + PALETTE + r")-\d{2,3}\b"
    r"|(?<![\w-])(?:bg|text|border|ring|fill|stroke)-\[(?:#|rgb|hsl|oklch)"
)


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    rule: str
    text: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.rule}: {self.text}"


def _is_test(path: Path) -> bool:
    name = path.name
    return (
        ".test." in name or ".spec." in name or name.startswith("test-") or name == "test-setup.ts"
    )


def _scan_code(rel: str, text: str) -> list[Finding]:
    out: list[Finding] = []
    for no, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if stripped.startswith(("//", "/*", "*")):
            continue
        if m := RAW_ELEMENT.search(line):
            out.append(
                Finding(rel, no, "R1 raw element", f"<{m.group(1)}> - use src/components/ui")
            )
        if (m := COLOUR_LITERAL.search(line)) or (m := PALETTE_CLASS.search(line)):
            out.append(Finding(rel, no, "R2 colour", f"{m.group(0)!r} - use a theme token"))
    return out


def check(root: Path) -> list[Finding]:
    src = root / SRC
    if not src.is_dir():
        return []
    findings: list[Finding] = []
    for path in sorted(src.rglob("*")):
        if not path.is_file():
            continue
        rel_path = path.relative_to(root)
        rel = rel_path.as_posix()
        if rel_path.is_relative_to(DESIGN_SYSTEM_DIR) or _is_test(path):
            continue
        if path.suffix == ".css":
            if rel_path != THEME_CSS:
                findings.append(
                    Finding(rel, 1, "R3 stylesheet", "only src/index.css (theme tokens) is allowed")
                )
            continue
        if path.suffix in {".tsx", ".ts", ".jsx", ".js"}:
            findings.extend(_scan_code(rel, path.read_text(encoding="utf-8")))
    return findings


def legacy_paths(root: Path) -> set[str]:
    cfg = root / "factory" / "factory.toml"
    if not cfg.is_file():
        return set()
    with cfg.open("rb") as fh:
        return set(tomllib.load(fh).get("ui", {}).get("legacy_paths", []))


def main(argv: list[str]) -> int:
    root = Path(argv[1]) if len(argv) > 1 else Path(".")
    legacy = legacy_paths(root)
    findings = check(root)
    failing = [f for f in findings if f.path not in legacy]
    tolerated = [f for f in findings if f.path in legacy]
    for f in failing:
        print(f"FAIL {f}")
    if tolerated:
        files = ", ".join(sorted({f.path for f in tolerated}))
        print(f"legacy (not failing, still to migrate): {len(tolerated)} finding(s) in {files}")
    print(f"ui-rules: {'FAIL' if failing else 'PASS'} ({len(failing)} problem(s))")
    return 1 if failing else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
