"""Tests for scripts/ui_rules.py (design-system gate)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "ui_rules", Path(__file__).resolve().parents[2] / "scripts" / "ui_rules.py"
)
assert _SPEC and _SPEC.loader
ui_rules = importlib.util.module_from_spec(_SPEC)
sys.modules["ui_rules"] = ui_rules
_SPEC.loader.exec_module(ui_rules)


def _write(root: Path, rel: str, text: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _rules(root: Path) -> list[str]:
    return [f"{f.path}:{f.rule}" for f in ui_rules.check(root)]


def test_clean_app_using_components_and_tokens_passes(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "frontend/src/App.tsx",
        'import { Button } from "@/components/ui/button";\n'
        'export const A = () => <Button className="bg-primary">Ok</Button>;\n',
    )
    _write(tmp_path, "frontend/src/index.css", ":root { --primary: oklch(0.2 0 0); }\n")
    assert _rules(tmp_path) == []
    assert ui_rules.main(["x", str(tmp_path)]) == 0


def test_raw_interactive_elements_fail(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "frontend/src/App.tsx",
        'export const A = () => (\n  <div>\n    <button type="button">x</button>\n'
        "    <input />\n    <select></select>\n  </div>\n);\n",
    )
    assert _rules(tmp_path) == ["frontend/src/App.tsx:R1 raw element"] * 3
    assert ui_rules.main(["x", str(tmp_path)]) == 1


def test_components_ui_tests_and_comments_are_exempt(tmp_path: Path) -> None:
    _write(
        tmp_path, "frontend/src/components/ui/button.tsx", "export const B = () => <button />;\n"
    )
    _write(tmp_path, "frontend/src/App.test.tsx", "render(<button />); const c = '#ff0000';\n")
    _write(
        tmp_path, "frontend/src/App.tsx", "// a <button> in a comment, colour #fff\nexport {};\n"
    )
    assert _rules(tmp_path) == []


def test_colour_literals_and_palette_classes_fail(tmp_path: Path) -> None:
    _write(tmp_path, "frontend/src/a.tsx", 'const s = { color: "#ffcc00" };\n')
    _write(tmp_path, "frontend/src/b.tsx", 'const c = "rgb(1, 2, 3)";\n')
    _write(
        tmp_path,
        "frontend/src/c.tsx",
        'export const C = () => <div className="hover:bg-gray-200 p-2" />;\n',
    )
    _write(
        tmp_path, "frontend/src/d.tsx", 'export const D = () => <div className="bg-[#123456]" />;\n'
    )
    assert _rules(tmp_path) == [f"frontend/src/{n}.tsx:R2 colour" for n in "abcd"]


def test_tokens_and_lookalikes_are_not_colours(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "frontend/src/a.tsx",
        'const x = <div className="bg-background text-muted-foreground border-border '
        'bg-note-yellow text-2xl" id="root" />;\nconst n = items[#private];\n',
    )
    assert _rules(tmp_path) == []


def test_only_the_theme_stylesheet_is_allowed(tmp_path: Path) -> None:
    _write(tmp_path, "frontend/src/index.css", "body { color: #000; }\n")
    _write(tmp_path, "frontend/src/styles.css", ".x { color: red; }\n")
    assert _rules(tmp_path) == ["frontend/src/styles.css:R3 stylesheet"]


def test_legacy_paths_are_reported_but_do_not_fail(tmp_path: Path, capsys) -> None:  # type: ignore[no-untyped-def]
    _write(tmp_path, "frontend/src/App.tsx", "export const A = () => <button />;\n")
    _write(tmp_path, "factory/factory.toml", '[ui]\nlegacy_paths = ["frontend/src/App.tsx"]\n')
    assert ui_rules.main(["x", str(tmp_path)]) == 0
    assert "legacy (not failing" in capsys.readouterr().out
