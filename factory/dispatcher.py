"""Deterministic dispatcher: a plain state machine. The LLM never decides the flow.

Labels are the state (visible on the GitHub board):
  factory:ready -> factory:in-progress -> factory:pr-open | factory:needs-human | factory:rejected
  (then factory:done when a person merges the pull request with merge-prs: factory/pulls.py)
"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import rules, slots
from .config import FACTORY_DIR, Config
from .ledger import Ledger
from .project import ProjectSync
from .runner import (
    FactoryError,
    GateResult,
    GitHub,
    StageResult,
    claude_version,
    git,
    run_claude,
    run_gates,
)

STATE_LABELS = [
    "factory:ready",
    "factory:in-progress",
    "factory:pr-open",
    "factory:needs-human",
    "factory:rejected",
    "factory:done",
]
RISK_LABELS = ["risk:low", "risk:medium", "risk:high"]
# First words of every comment the factory writes: never fed back to a stage.
FACTORY_MARK = "**Software factory**"
# Only comments by people with write access reach the prompts.
TRUSTED_AUTHORS = ("OWNER", "MEMBER", "COLLABORATOR")


def clarifications(issue: dict[str, Any]) -> str:
    """Maintainers' comments on the issue (answers to needs-info), as an extra section."""
    notes = [
        str(c.get("body", "")).strip()
        for c in issue.get("comments", [])
        if c.get("authorAssociation") in TRUSTED_AUTHORS
        and not str(c.get("body", "")).startswith(FACTORY_MARK)
    ]
    if not notes:
        return ""
    return "\n\n## Clarifications from the maintainers (issue comments, oldest first)\n\n" + (
        "\n\n---\n\n".join(notes)
    )


def render(template_name: str, **values: Any) -> str:
    prompts = FACTORY_DIR / "prompts"
    text = (prompts / f"{template_name}.md").read_text(encoding="utf-8")
    # One list for the builder and the reviewer: the builder knows what will be checked.
    checklist = (prompts / "review_checklist.md").read_text(encoding="utf-8").strip()
    text = text.replace("{review_checklist}", checklist)
    for key, val in values.items():
        text = text.replace("{" + key + "}", str(val))
    return text


def schema(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FACTORY_DIR / "schemas" / f"{name}.json").read_text())
    return data


@dataclass
class RunState:
    issue: int
    run_id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    risk: str = "medium"
    # Number of the goal of MISSION.md the issue serves ('' when the mission lists none).
    objective: str = ""
    stages: list[dict[str, Any]] = field(default_factory=list)

    @property
    def cost(self) -> float:
        return round(sum(s["cost_usd"] for s in self.stages), 4)


@dataclass(frozen=True)
class Problem:
    """Work for the fix stage. `reason` goes to the ledger: why each fix was needed."""

    reason: str  # builder_stopped | gates | diff_rules | review
    text: str


def gates_problem(failed: list[GateResult], tail_lines: int) -> Problem:
    """Name each failed gate and give its own output, so the fix stage starts from the cause."""
    parts = [
        f"### `{g.command}` failed\n```\n"
        + "\n".join(g.output.splitlines()[-tail_lines:])
        + "\n```"
        for g in failed
    ]
    again = ", ".join(f"`{g.command}`" for g in failed)
    return Problem(
        "gates",
        "Failed checks (each with the last lines of its output):\n\n"
        + "\n\n".join(parts)
        + f"\n\nWhile fixing, re-run only what failed: {again}.",
    )


class Stop(Exception):
    """Controlled end of a run with a final label and a comment for the human."""

    def __init__(self, label: str, message: str) -> None:
        super().__init__(message)
        self.label = label
        self.message = message


class Dispatcher:
    def __init__(
        self, repo: Path, cfg: Config | None = None, ledger: Ledger | None = None, log: Any = print
    ) -> None:
        self.repo = repo
        self.cfg = cfg or Config.load()
        self.ledger = ledger or Ledger(repo / ".factory" / "ledger.jsonl")
        # One line per finished run with its outcome: the data behind the roadmap thresholds.
        self.runs = Ledger(self.ledger.path.with_name("runs.jsonl"))
        # One line per round of gates: result and time of every command.
        self.gate_log = Ledger(self.ledger.path.with_name("gates.jsonl"))
        self.gh = GitHub(repo)
        self.log = log
        # Mirrors the label state into a GitHub Project field ([project] in factory.toml).
        self.project = ProjectSync.from_config(self.cfg, repo, log)
        self.timeout = int(self.cfg.limits["stage_timeout_seconds"])
        # Where the run slots live, and the one this run holds while it works an issue.
        self.state_dir = repo / ".factory"
        self.slot: slots.Slot | None = None

    # --- budget ------------------------------------------------------------------
    def remaining_today(self) -> float:
        """What can still be spent today: the budget, minus what was spent, minus what the
        other issues running right now may still spend (their reservations)."""
        left = float(self.cfg.limits["daily_budget_usd"]) - self.ledger.spent_today()
        if self.slot is not None:
            left -= slots.reserved_by_others(self.state_dir, self.slot, self.ledger.spent_on_run)
        return round(left, 4)

    def require_budget(self, needed: float, what: str, st: RunState | None = None) -> None:
        """Stop when `needed` is not available; otherwise reserve it for this run, so that a
        run starting at the same time cannot count on the same money."""
        with slots.guard(self.state_dir):
            left = self.remaining_today()
            if needed > left:
                raise Stop(
                    "factory:ready",
                    f"Budget giornaliero insufficiente per {what}: servono fino a "
                    f"{needed:.2f} USD, restano {left:.2f} USD. Riprova domani.",
                )
            if self.slot is not None and st is not None:
                slots.write(self.slot, st.issue, st.run_id, st.cost + needed)

    # --- stage execution -------------------------------------------------------------
    def stage(
        self,
        st: RunState,
        name: str,
        prompt: str,
        cwd: Path,
        with_schema: str | None = None,
        reason: str = "",
    ) -> StageResult:
        spec = self.cfg.stage(name, st.risk)
        self.log(f"  [{name}] model={spec.model} cap={spec.budget_usd:.2f} USD")
        res = run_claude(
            prompt,
            cwd=cwd,
            model=spec.model,
            budget_usd=spec.budget_usd,
            tools=spec.tools,
            timeout=self.timeout,
            schema=schema(with_schema) if with_schema else None,
        )
        entry = {
            "run_id": st.run_id,
            "issue": st.issue,
            "stage": name,
            "model": spec.model,
            "risk": st.risk,
            "cap_usd": spec.budget_usd,
            "cost_usd": round(res.cost_usd, 4),
            "duration_ms": res.duration_ms,
            "num_turns": res.num_turns,
            "input_tokens": res.input_tokens,
            "output_tokens": res.output_tokens,
            "ok": res.ok,
            "error": res.error,
            "billing": self.cfg.billing_mode,
            # What really ran: needed to compare costs and results across time.
            "models": list(res.models),
            "cli": claude_version(),
            # Only for fix: what sent the work back (see Problem).
            **({"reason": reason} if reason else {}),
        }
        self.ledger.append(entry)
        st.stages.append(entry)
        self.log(
            f"  [{name}] ok={res.ok} cost={res.cost_usd:.3f} turns={res.num_turns}"
            + (f" error={res.error}" if res.error else "")
        )
        return res

    # --- worktree helpers ----------------------------------------------------------------
    def worktree(self, issue: int) -> tuple[Path, str]:
        branch = f"factory/issue-{issue}"
        path = self.repo / ".worktrees" / f"issue-{issue}"
        # One run at a time changes the list of worktrees and fetches: git locks the repository
        # for these commands, and a second one started at the same moment would fail.
        with slots.guard(self.state_dir):
            if path.exists():
                git(self.repo, "worktree", "remove", "--force", str(path))
            git(self.repo, "worktree", "prune")
            git(self.repo, "fetch", "origin", "main", check=False)
            ref = (
                "origin/main"
                if git(self.repo, "rev-parse", "--verify", "-q", "origin/main", check=False).strip()
                else "main"
            )
            # Pin the base to a commit id: if main moves while the run is going (a push, a
            # merge), the diff and the guards must still compare only against what the builder
            # started from.
            base = git(self.repo, "rev-parse", ref).strip()
            git(self.repo, "worktree", "add", "-B", branch, str(path), base)
        return path, base

    def diff(self, wt: Path, base: str) -> tuple[str, list[str], int]:
        git(wt, "add", "-A")
        text = git(wt, "diff", "--cached", base)
        files = [f for f in git(wt, "diff", "--cached", "--name-only", base).splitlines() if f]
        stat = git(wt, "diff", "--cached", "--numstat", base)
        lines = 0
        for row in stat.splitlines():
            a, d, *_ = row.split("\t")
            lines += (int(a) if a.isdigit() else 0) + (int(d) if d.isdigit() else 0)
        git(wt, "reset", "-q")
        return text, files, lines

    def rewritten(self, wt: Path, base: str) -> list[str]:
        """Files that existed at the base and that the change edits or deletes (a rename
        counts as a deletion)."""
        git(wt, "add", "-A")
        out = git(wt, "diff", "--cached", "--name-only", "--no-renames", "--diff-filter=MD", base)
        git(wt, "reset", "-q")
        return [f for f in out.splitlines() if f]

    def guarded_diff(self, wt: Path, base: str) -> tuple[str, rules.GuardResult]:
        """The diff and its guards; stops the run before any further spend when they block."""
        diff, files, n_lines = self.diff(wt, base)
        if not files:
            raise Stop("factory:needs-human", "Il builder non ha prodotto modifiche.")
        limit = int(self.cfg.limits["max_diff_lines"])
        guard = rules.check_diff(
            files,
            n_lines,
            self.cfg.protected_paths,
            self.cfg.sensitive_paths,
            limit,
            self.cfg.append_only_paths,
            self.rewritten(wt, base),
        )
        if guard.blocked:
            raise Stop("factory:needs-human", f"Guard bloccante: {guard.summary()}")
        if guard.too_big:
            raise Stop(
                "factory:needs-human",
                f"Diff troppo grande ({n_lines} righe, limite {limit}): dividi la issue in parti "
                f"più piccole. Nessuna PR aperta; il lavoro resta in `.worktrees/{wt.name}`.",
            )
        return diff, guard

    def gates(self, st: RunState, wt: Path) -> list[GateResult]:
        """One round of gates: the setup alone, then every command at the same time.

        Returns the failed ones; time and result of each go to gates.jsonl.
        """
        setup = self.cfg.gates_setup
        results = run_gates([setup], wt, self.timeout) if setup else []
        if all(g.ok for g in results):
            results += run_gates(self.cfg.gates_commands, wt, self.timeout)
        failed = [g for g in results if not g.ok]
        self.gate_log.append(
            {
                "run_id": st.run_id,
                "issue": st.issue,
                "ok": not failed,
                "gates": [{"command": g.command, "ok": g.ok, "ms": g.ms} for g in results],
            }
        )
        for g in results:
            self.log(f"  [gate] {'PASS' if g.ok else 'FAIL'} {g.ms / 1000:.0f}s {g.command}")
        return failed

    def gates_with_fixes(
        self,
        st: RunState,
        wt: Path,
        issue: dict[str, Any],
        problem: Problem | None = None,
        extra_fix: bool = False,
        diff_check: Callable[[], str | None] | None = None,
    ) -> None:
        """Run deterministic gates; on failure send the output to the fix stage.

        diff_check runs once the gates pass (free, deterministic rules on the diff); a problem
        it returns is handled like a gate failure.
        At most max_fix_attempts fix runs (+1 when extra_fix, used for review findings):
        exactly what Config.worst_case_after_intake assumes.
        """
        allowed = int(self.cfg.limits["max_fix_attempts"]) + (1 if extra_fix else 0)
        used = 0
        while True:
            if problem is not None:
                if used >= allowed:
                    raise Stop(
                        "factory:needs-human",
                        f"I gate deterministici falliscono ancora dopo {used} fix.\n\n"
                        f"{problem.text}",
                    )
                self.stage(
                    st,
                    "fix",
                    render(
                        "fix",
                        number=st.issue,
                        title=issue["title"],
                        body=issue["body"],
                        problems=problem.text,
                    ),
                    wt,
                    reason=problem.reason,
                )
                used += 1
            if failed := self.gates(st, wt):
                problem = gates_problem(failed, self.cfg.feedback_tail_lines)
                continue
            broken = diff_check() if diff_check else None
            if broken is None:
                return
            problem = Problem("diff_rules", broken)
            self.log("  [diff rules] FAIL")

    # --- main flow ------------------------------------------------------------------------
    def run_issue(self, number: int) -> str:
        st = RunState(issue=number)
        with self.lock(st):
            issue = self.gh.issue(number)
            self.log(f"Issue #{number}: {issue['title']} (run {st.run_id})")
            try:
                result = self._flow(st, issue)
            except Stop as stop:
                self.finish(st, stop.label, stop.message)
                return stop.label
            except FactoryError as err:
                self.finish(
                    st, "factory:needs-human", f"Errore tecnico del dispatcher:\n```\n{err}\n```"
                )
                raise
            except BaseException as err:
                # Ctrl+C or a bug: never leave the issue in factory:in-progress.
                what = (
                    "interrotta a mano"
                    if isinstance(err, KeyboardInterrupt)
                    else f"fermata da un errore inatteso: `{err!r}`"
                )
                with suppress(FactoryError):
                    self.finish(
                        st,
                        "factory:needs-human",
                        f"Run {what}. Rimetti `factory:ready` per rilanciarla.",
                    )
                raise
            return result

    def _flow(self, st: RunState, issue: dict[str, Any]) -> str:
        number = st.issue
        # 0. Deterministic readiness checks (free).
        if issue.get("state", "OPEN").upper() != "OPEN":
            raise Stop("factory:rejected", "Issue non aperta.")
        if "factory:ready" not in issue["labels"]:
            raise FactoryError(f"issue #{number} non ha la label factory:ready")
        mission = self.repo / "MISSION.md"
        goals = rules.objectives(mission.read_text(encoding="utf-8") if mission.exists() else "")
        problems = rules.readiness_problems(issue["title"], issue["body"], goals)
        st.objective = rules.objective_of(issue["body"]) if goals else ""
        if problems:
            raise Stop("factory:needs-human", "Issue non pronta:\n- " + "\n- ".join(problems))
        criteria = rules.acceptance_criteria(issue["body"])
        human_risk = next((r.split(":")[1] for r in issue["labels"] if r in RISK_LABELS), None)
        hint = rules.risk_hint(issue["body"])
        if url := self.gh.open_pr(f"factory/issue-{number}"):
            raise Stop(
                "factory:needs-human",
                f"Esiste già una PR aperta per questa issue: {url}. "
                "Uniscila o chiudila prima di rilanciare.",
            )
        # From here on the stages also read the maintainers' answers given in the comments.
        issue = {**issue, "body": issue["body"] + clarifications(issue)}

        # 1. Budget check for intake, then mark in progress.
        self.require_budget(
            self.cfg.stage("intake").budget_usd + self.cfg.overshoot, "l'intake", st
        )
        self.gh.set_state(number, add=["factory:in-progress"], remove=["factory:ready"])
        self.project.sync_number(number)

        # 2. Intake (read-only, structured).
        res = self.stage(
            st,
            "intake",
            render("intake", number=number, title=issue["title"], body=issue["body"]),
            self.repo,
            "intake",
        )
        if not res.ok:
            raise Stop("factory:needs-human", f"Intake fallito: {res.error}")
        intake = res.data
        # Risk = the highest among: human label, issue hint, intake assessment.
        st.risk = rules.max_risk(human_risk, hint, intake.get("risk"))
        if intake["decision"] == "reject":
            raise Stop(
                "factory:rejected", "Rifiutata dall'intake:\n- " + "\n- ".join(intake["reasons"])
            )
        if intake["decision"] == "needs_info":
            raise Stop(
                "factory:needs-human", "Servono chiarimenti:\n- " + "\n- ".join(intake["questions"])
            )
        if st.risk == "high" and not self.cfg.limits.get("allow_high_risk", False):
            raise Stop(
                "factory:needs-human",
                "Rischio alto: per policy (allow_high_risk=false) va gestita da una persona.\n- "
                + "\n- ".join(intake["reasons"]),
            )

        # 3. Budget check for the worst case of the rest of the run, at the real risk.
        self.require_budget(self.cfg.worst_case_after_intake(st.risk), f"rischio {st.risk}", st)

        # 4. Build in an isolated worktree.
        wt, base = self.worktree(number)
        res = self.stage(
            st,
            "implement",
            render(
                "implement",
                number=number,
                title=issue["title"],
                body=issue["body"],
                scope_summary=intake["scope_summary"],
            ),
            wt,
        )
        first_problem = (
            None
            if res.ok
            else Problem(
                "builder_stopped", f"The builder stopped early ({res.error}). Finish the job."
            )
        )

        def diff_check() -> str | None:
            # Every criterion has a test that names it; no check is switched off; no
            # credential is written in a file.
            return rules.diff_problems(
                self.diff(wt, base)[0], criteria, self.cfg.secret_scan_exclude
            )

        self.gates_with_fixes(st, wt, issue, first_problem, diff_check=diff_check)

        # 5. Deterministic guards on the diff.
        diff, guard = self.guarded_diff(wt, base)

        # 6. Independent review (fresh context, model by risk), at most N rounds of changes.
        review: dict[str, Any] = {}
        for rnd in range(int(self.cfg.limits["max_review_rounds"]) + 1):
            res = self.stage(
                st,
                "review",
                render(
                    "review", number=number, title=issue["title"], body=issue["body"], diff=diff
                ),
                wt,
                "review",
            )
            if not res.ok:
                raise Stop("factory:needs-human", f"Review fallita: {res.error}")
            review = res.data
            if review["verdict"] == "approve":
                break
            if rnd == int(self.cfg.limits["max_review_rounds"]):
                raise Stop(
                    "factory:needs-human",
                    "La review chiede ancora modifiche:\n" + _findings_md(review),
                )
            self.gates_with_fixes(
                st,
                wt,
                issue,
                Problem("review", "Reviewer findings:\n" + _findings_md(review)),
                extra_fix=True,
                diff_check=diff_check,
            )
            diff, guard = self.guarded_diff(wt, base)

        # 7. Holdout validation against acceptance criteria only.
        crit_md = "\n".join(f"- {c.id}: {c.text}" for c in criteria)
        res = self.stage(
            st, "validate", render("validate", criteria=crit_md, diff=diff), wt, "validate"
        )
        if not res.ok:
            raise Stop("factory:needs-human", f"Validazione fallita: {res.error}")
        verdicts = {c["id"].upper(): c for c in res.data.get("criteria", [])}
        missing = [c.id for c in criteria if c.id not in verdicts]
        unmet = [c.id for c in criteria if c.id in verdicts and not verdicts[c.id]["met"]]
        validation_ok = not missing and not unmet

        # 8. Commit + push + PR (deterministic text).
        git(wt, "add", "-A")
        git(
            wt,
            "commit",
            "-q",
            "-m",
            f"{issue['title']} (#{number})\n\nCloses #{number}\n\n"
            f"Factory-Run: {st.run_id}\nRisk: {st.risk}",
        )
        git(wt, "push", "-q", "-f", "origin", f"factory/issue-{number}")
        needs_human = guard.needs_human or not validation_ok
        # What the runs of this issue that opened no pull request cost: the release notes
        # read it from here, the only place GitHub keeps it next to the merge.
        earlier = self.ledger.spent_on_issue(number) - self.ledger.spent_on_issue(number, st.run_id)
        body = _pr_body(
            st, intake, review, verdicts, criteria, guard, validation_ok, max(earlier, 0.0)
        )
        labels = [f"risk:{st.risk}", "factory:pr-open"] + (
            ["factory:needs-human"] if needs_human else []
        )
        pr_url = self.gh.create_pr(
            f"factory/issue-{number}", f"{issue['title']} (#{number})", body, labels
        )
        self.log(f"  PR: {pr_url}")
        if self.cfg.limits.get("auto_merge") and st.risk == "low" and not needs_human:
            self.gh.auto_merge(pr_url)
            self.log("  auto-merge abilitato (rischio basso, tutto verde)")
        final = "factory:needs-human" if needs_human else "factory:pr-open"
        note = f"PR aperta: {pr_url}" + (
            "\n\nAttenzione: "
            + (
                "; ".join(
                    ([guard.summary()] if guard.needs_human else [])
                    + (
                        [f"criteri non soddisfatti: {', '.join(unmet + missing)}"]
                        if not validation_ok
                        else []
                    )
                )
            )
            if needs_human
            else ""
        )
        self.finish(st, final, note)
        self.cleanup(number)
        return final

    # --- end of run ------------------------------------------------------------------------
    def finish(self, st: RunState, label: str, message: str) -> None:
        cost_lines = "\n".join(
            f"| {s['stage']} | {s['model']} | {s['cost_usd']:.3f} | {s['cap_usd']:.2f} |"
            f" {s['duration_ms'] / 1000:.0f}s |"
            for s in st.stages
        )
        unit = "USD equivalenti (abbonamento)" if self.cfg.billing_mode == "subscription" else "USD"
        comment = (
            f"{FACTORY_MARK} – run `{st.run_id}` – esito: `{label}`\n\n{message}\n\n"
            f"| stage | modello | costo | cap | durata |\n|---|---|---|---|---|\n{cost_lines}\n\n"
            f"Totale: **{st.cost:.2f} {unit}**"
        )
        self.runs.append(
            {
                "run_id": st.run_id,
                "issue": st.issue,
                "risk": st.risk,
                "objective": st.objective,
                "outcome": label,
                "cost_usd": st.cost,
                "stages": [s["stage"] for s in st.stages],
            }
        )
        self.gh.set_state(
            st.issue, add=[label], remove=[lbl for lbl in STATE_LABELS if lbl != label]
        )
        self.project.sync_number(st.issue)
        self.gh.comment(st.issue, comment)
        self.log(
            f"=> {label} | costo run {st.cost:.2f} | speso oggi {self.ledger.spent_today():.2f}"
        )

    def cleanup(self, issue: int) -> None:
        path = self.repo / ".worktrees" / f"issue-{issue}"
        if path.exists():
            with slots.guard(self.state_dir):
                git(self.repo, "worktree", "remove", "--force", str(path), check=False)

    @contextmanager
    def lock(self, st: RunState) -> Iterator[None]:
        """Hold one of the `max_parallel` run slots for the whole run of an issue.

        From the second slot on, the browser tests of this run get their own ports: the gates
        and the agents started by this process inherit them from the environment.
        """
        limit = int(self.cfg.limits.get("max_parallel", 1))
        with slots.guard(self.state_dir):
            slot = slots.acquire(self.state_dir, limit, st.issue, st.run_id, self.log)
        app = self.cfg.raw.get("app", {})
        ports = slots.port_env(
            slot, int(app.get("e2e_frontend_port", 5273)), int(app.get("e2e_backend_port", 8100))
        )
        before = {name: os.environ.get(name) for name in ports}
        if slot.index > 1:
            os.environ.update(ports)
        self.slot = slot
        try:
            yield
        finally:
            self.slot = None
            for name, value in before.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value
            slot.path.unlink(missing_ok=True)


def _findings_md(review: dict[str, Any]) -> str:
    return (
        "\n".join(
            f"- **{f['severity']}** `{f['file']}`: {f['issue']}" for f in review.get("findings", [])
        )
        or "- (nessun dettaglio)"
    )


def _pr_body(
    st: RunState,
    intake: dict[str, Any],
    review: dict[str, Any],
    verdicts: dict[str, Any],
    criteria: list[rules.AcceptanceCriterion],
    guard: rules.GuardResult,
    validation_ok: bool,
    earlier: float = 0.0,
) -> str:
    rows = "\n".join(
        f"| {c.id} | {'✅' if verdicts.get(c.id, {}).get('met') else '❌'} | "
        f"{verdicts.get(c.id, {}).get('evidence', 'mancante').replace('|', '/')} |"
        for c in criteria
    )
    costs = "\n".join(f"| {s['stage']} | {s['model']} | {s['cost_usd']:.3f} |" for s in st.stages)
    return (
        f"Closes #{st.issue}\n\n"
        f"**Rischio:** `{st.risk}` · **Run:** `{st.run_id}` · **Costo:** {st.cost:.2f} USD"
        + (f" · **Tentativi precedenti:** {earlier:.2f} USD" if earlier >= 0.005 else "")
        + (f" · **Obiettivo:** {st.objective}" if st.objective else "")
        + "\n\n"
        f"### Scope (intake)\n{intake.get('scope_summary', '')}\n\n"
        f"### Validazione criteri di accettazione {'✅' if validation_ok else '❌'}\n"
        f"| AC | esito | evidenza |\n|---|---|---|\n{rows}\n\n"
        f"### Review ({review.get('verdict', '-')})\n{_findings_md(review)}\n\n"
        f"### Guard deterministici\n{guard.summary()} · righe diff: {guard.diff_lines}\n\n"
        f"### Costi\n| stage | modello | USD |\n|---|---|---|\n{costs}\n\n"
        "_Il merge resta una decisione umana: controlla diff e test prima di approvare._"
    )
