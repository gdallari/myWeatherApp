"""Deterministic checks: issue readiness and diff guards. No LLM in here."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field

from . import secret_scan

AC_LINE = re.compile(
    r"^\s*[-*]?\s*(AC\d+)\s*[:.)-]\s*(GIVEN\b.+?\bWHEN\b.+?\bTHEN\b.+)$", re.IGNORECASE
)


@dataclass(frozen=True)
class AcceptanceCriterion:
    id: str
    text: str


def section(body: str, heading: str) -> str:
    """Return the text under a '### heading' (GitHub issue forms render fields like that)."""
    pattern = re.compile(rf"^#{{2,4}}\s*{re.escape(heading)}\s*$", re.IGNORECASE | re.MULTILINE)
    m = pattern.search(body)
    if not m:
        return ""
    rest = body[m.end() :]
    nxt = re.search(r"^#{2,4}\s", rest, re.MULTILINE)
    return (rest[: nxt.start()] if nxt else rest).strip()


def acceptance_criteria(body: str) -> list[AcceptanceCriterion]:
    text = section(body, "Acceptance criteria") or body
    out = []
    for line in text.splitlines():
        m = AC_LINE.match(line)
        if m:
            out.append(AcceptanceCriterion(id=m.group(1).upper(), text=m.group(2).strip()))
    return out


def risk_hint(body: str) -> str | None:
    value = section(body, "Risk hint").lower()
    for r in ("high", "medium", "low"):
        if r in value:
            return r
    return None


GOALS_HEADING = re.compile(r"^#{2,4}\s*(?:Obiettivi|Objectives)\b.*$", re.IGNORECASE | re.MULTILINE)
GOAL_LINE = re.compile(r"^\s*(\d+)[.)]\s+(.+?)\s*$")


def objectives(mission: str) -> dict[str, str]:
    """The numbered goals of MISSION.md ('## Obiettivi ...'), {'1': text}. A goal still to be
    written (TODO) does not count: with no real goal, issues are not asked to name one."""
    m = GOALS_HEADING.search(mission)
    if not m:
        return {}
    rest = mission[m.end() :]
    nxt = re.search(r"^#{2,4}\s", rest, re.MULTILINE)
    goals = {}
    for line in (rest[: nxt.start()] if nxt else rest).splitlines():
        if (g := GOAL_LINE.match(line)) and not g.group(2).upper().startswith("TODO"):
            goals[g.group(1)] = g.group(2)
    return goals


def objective_of(body: str) -> str:
    """Number of the goal an issue serves, written under '### Objective' ('' when missing)."""
    m = re.search(r"\d+", section(body, "Objective"))
    return m.group(0) if m else ""


def readiness_problems(title: str, body: str, goals: dict[str, str] | None = None) -> list[str]:
    problems = []
    if goals and objective_of(body) not in goals:
        problems.append(
            "Sezione 'Objective' mancante o non valida: scrivi il numero dell'obiettivo di "
            f"MISSION.md a cui serve la issue ({', '.join(sorted(goals, key=int))})."
        )
    if len(title.strip()) < 8:
        problems.append("Titolo troppo corto (min 8 caratteri).")
    acs = acceptance_criteria(body)
    if not acs:
        problems.append(
            "Nessun criterio di accettazione valido. Formato: 'AC1: GIVEN ... WHEN ... THEN ...'"
        )
    ids = [a.id for a in acs]
    if len(ids) != len(set(ids)):
        problems.append("ID dei criteri di accettazione duplicati.")
    if not section(body, "Context"):
        problems.append("Sezione 'Context' mancante o vuota.")
    return problems


# --- diff guards ---------------------------------------------------------------


@dataclass
class GuardResult:
    protected_hits: list[str] = field(default_factory=list)
    sensitive_hits: list[str] = field(default_factory=list)
    # Files of an append-only folder (schema migrations) that the change edits or deletes.
    rewritten_hits: list[str] = field(default_factory=list)
    diff_lines: int = 0
    too_big: bool = False

    @property
    def blocked(self) -> bool:
        return bool(self.protected_hits or self.rewritten_hits)

    @property
    def needs_human(self) -> bool:
        return self.blocked or self.too_big or bool(self.sensitive_hits)

    def summary(self) -> str:
        parts = []
        if self.protected_hits:
            parts.append("file protetti modificati: " + ", ".join(self.protected_hits))
        if self.rewritten_hits:
            parts.append(
                "file che si possono solo aggiungere (migrazioni già unite) modificati o "
                "cancellati: " + ", ".join(self.rewritten_hits)
            )
        if self.sensitive_hits:
            parts.append(
                "file sensibili (dipendenze, design system) modificati: "
                + ", ".join(self.sensitive_hits)
            )
        if self.too_big:
            parts.append(f"diff troppo grande ({self.diff_lines} righe)")
        return "; ".join(parts) or "ok"


def _matches(path: str, prefixes: list[str]) -> bool:
    for p in prefixes:
        if p.endswith("/"):
            if path.startswith(p):
                return True
        elif path == p or path.startswith(p + "/") or (p == ".env" and path.startswith(".env")):
            return True
    return False


def check_diff(
    changed_files: list[str],
    diff_lines: int,
    protected: list[str],
    sensitive: list[str],
    max_diff_lines: int,
    append_only: Iterable[str] = (),
    rewritten: Iterable[str] = (),
) -> GuardResult:
    """`rewritten` = the files that existed before the change and that it edits or deletes."""
    r = GuardResult(diff_lines=diff_lines)
    r.rewritten_hits = sorted(f for f in rewritten if _matches(f, list(append_only)))
    r.protected_hits = sorted(f for f in changed_files if _matches(f, protected))
    r.sensitive_hits = sorted(f for f in changed_files if _matches(f, sensitive))
    r.too_big = diff_lines > max_diff_lines
    return r


# --- checks on the added lines of the diff -------------------------------------------

CODE_SUFFIXES = (".py", ".ts", ".tsx", ".js", ".jsx")
# Markers that switch a check off instead of fixing the code or the test.
SUPPRESSION = re.compile(
    r"#\s*noqa\b|#\s*type:\s*ignore|#\s*pragma:\s*no cover"
    r"|@ts-(?:ignore|expect-error|nocheck)|biome-ignore|eslint-disable"
    r"|\b(?:it|test|describe)\.(?:skip|only|fixme|todo)\b|\bx(?:it|describe)\("
    r"|pytest\.mark\.(?:skip|skipif|xfail)|pytest\.(?:skip|xfail)\("
)


def added_lines(diff: str) -> list[tuple[str, str]]:
    """(path, text) of every line a unified diff adds."""
    out: list[tuple[str, str]] = []
    path = ""
    in_hunk = False
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            in_hunk = False
        elif not in_hunk and line.startswith("+++ "):
            path = line[6:] if line.startswith("+++ b/") else ""
        elif line.startswith("@@"):
            in_hunk = True
        elif in_hunk and line.startswith("+") and path:
            out.append((path, line[1:]))
    return out


def suppression_hits(diff: str) -> list[str]:
    """'path: marker' for every added code line that disables a lint, type or test check."""
    hits = set()
    for path, text in added_lines(diff):
        if path.endswith(CODE_SUFFIXES) and (m := SUPPRESSION.search(text)):
            hits.add(f"{path}: {m.group(0)}")
    return sorted(hits)


def _is_test_file(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return (
        "/tests/" in f"/{path}"
        or "/e2e/" in f"/{path}"
        or name.startswith("test_")
        or ".test." in name
        or ".spec." in name
    )


def criteria_without_test(diff: str, criteria: list[AcceptanceCriterion]) -> list[str]:
    """Ids of the criteria that no added test names (test_acN_... / it("ACN: ..."))."""
    added = "\n".join(text for path, text in added_lines(diff) if _is_test_file(path))
    missing = []
    for c in criteria:
        n = c.id[2:]
        named = re.compile(
            rf"\btest_ac{n}(?!\d)|\b(?:it|test)\(\s*[\"'`]AC{n}(?!\d)", re.IGNORECASE
        )
        if not named.search(added):
            missing.append(c.id)
    return missing


def diff_problems(
    diff: str, criteria: list[AcceptanceCriterion], secret_exclude: Iterable[str] = ()
) -> str | None:
    """Text for the fix stage when the diff breaks a deterministic rule, else None."""
    parts = []
    if found := secret_scan.hits(added_lines(diff), secret_exclude):
        parts.append(
            "The change writes credentials into files. Remove them and read the value from an "
            "environment variable instead (tests use an obviously fake value):\n"
            + "\n".join(f"- {h}" for h in found)
        )
    if missing := criteria_without_test(diff, criteria):
        parts.append(
            "No added test names these acceptance criteria: "
            + ", ".join(missing)
            + '. Add a test per criterion: `test_acN_...` (Python) or `it("ACN: ...")` / '
            '`test("ACN: ...")` (TypeScript).'
        )
    if hits := suppression_hits(diff):
        parts.append(
            "The change switches checks off instead of fixing the cause. Remove these markers:\n"
            + "\n".join(f"- {h}" for h in hits)
        )
    return "\n\n".join(parts) or None


def max_risk(*risks: str | None) -> str:
    order = {"low": 0, "medium": 1, "high": 2}
    present = [r for r in risks if r in order]
    return max(present, key=lambda r: order[r]) if present else "medium"
