"""Thin wrappers around external commands: git, gh, claude, gates."""

from __future__ import annotations

import contextlib
import functools
import json
import os
import shlex
import signal
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class FactoryError(RuntimeError):
    pass


def _kill_group(proc: subprocess.Popen[str]) -> None:
    """Kill the command and everything it started (dev servers, browsers, subagents)."""
    with contextlib.suppress(ProcessLookupError, PermissionError):
        if hasattr(os, "killpg"):
            os.killpg(proc.pid, signal.SIGKILL)
        else:
            proc.kill()
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.communicate(timeout=5)


def run_group(
    cmd: list[str] | str,
    cwd: Path | None = None,
    timeout: int | None = None,
    input_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    """subprocess.run in its own process group: on timeout or interruption nothing survives.

    stdin is never the terminal, so a command can never stop to ask a question.
    """
    proc = subprocess.Popen(
        cmd,
        shell=isinstance(cmd, str),
        cwd=cwd,
        text=True,
        stdin=subprocess.PIPE if input_text is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    try:
        out, err = proc.communicate(input_text, timeout=timeout)
    except BaseException:
        _kill_group(proc)
        raise
    return subprocess.CompletedProcess(cmd, proc.returncode, out, err)


def run(
    cmd: list[str],
    cwd: Path | None = None,
    timeout: int | None = None,
    check: bool = True,
    input_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    proc = run_group(cmd, cwd=cwd, timeout=timeout, input_text=input_text)
    if check and proc.returncode != 0:
        raise FactoryError(f"{shlex.join(cmd)} -> exit {proc.returncode}\n{proc.stderr[-2000:]}")
    return proc


def gh_bin() -> str:
    return os.environ.get("FACTORY_GH_BIN", "gh")


def claude_bin() -> str:
    return os.environ.get("FACTORY_CLAUDE_BIN", "claude")


# --- GitHub ---------------------------------------------------------------------


class GitHub:
    def __init__(self, cwd: Path) -> None:
        self.cwd = cwd

    def _gh(self, *args: str) -> str:
        return run([gh_bin(), *args], cwd=self.cwd).stdout

    def issue(self, number: int) -> dict[str, Any]:
        out = self._gh(
            "issue", "view", str(number), "--json", "number,title,body,labels,state,comments"
        )
        data: dict[str, Any] = json.loads(out)
        data["labels"] = [lbl["name"] for lbl in data.get("labels", [])]
        return data

    def open_pr(self, branch: str) -> str:
        """URL of the open PR for a branch, or '' when there is none."""
        out = self._gh("pr", "list", "--head", branch, "--state", "open", "--json", "url")
        prs: list[dict[str, str]] = json.loads(out or "[]")
        return prs[0]["url"] if prs else ""

    def ready_issues(self) -> list[int]:
        out = self._gh(
            "issue",
            "list",
            "--label",
            "factory:ready",
            "--state",
            "open",
            "--json",
            "number,createdAt",
            "--limit",
            "100",
        )
        items = sorted(json.loads(out), key=lambda i: (i["createdAt"], i["number"]))
        return [int(i["number"]) for i in items]

    def all_issues(self, limit: int = 200) -> list[dict[str, Any]]:
        """Open and closed issues with label names (read-only, used by the dashboard)."""
        out = self._gh(
            "issue",
            "list",
            "--state",
            "all",
            "--limit",
            str(limit),
            "--json",
            "number,title,labels,state,url,updatedAt",
        )
        items: list[dict[str, Any]] = json.loads(out)
        for item in items:
            item["labels"] = [lbl["name"] for lbl in item.get("labels", [])]
        return items

    def set_state(self, number: int, add: list[str], remove: list[str]) -> None:
        args = ["issue", "edit", str(number)]
        for a in add:
            args += ["--add-label", a]
        for r in remove:
            args += ["--remove-label", r]
        self._gh(*args)

    def comment(self, number: int, body: str) -> None:
        self._gh("issue", "comment", str(number), "--body", body)

    def create_pr(self, branch: str, title: str, body: str, labels: list[str]) -> str:
        args = [
            "pr",
            "create",
            "--head",
            branch,
            "--base",
            "main",
            "--title",
            title,
            "--body",
            body,
        ]
        for lbl in labels:
            args += ["--label", lbl]
        return self._gh(*args).strip()

    def auto_merge(self, pr_url: str) -> None:
        self._gh("pr", "merge", pr_url, "--squash", "--auto", "--delete-branch")

    # --- pull requests kept in line with main (factory/pulls.py) ---------------------
    def open_prs(self) -> list[dict[str, Any]]:
        """Open pull requests, lowest number first, with label names and comment bodies."""
        out = self._gh(
            "pr",
            "list",
            "--state",
            "open",
            "--limit",
            "100",
            "--json",
            "number,title,headRefName,mergeStateStatus,labels,comments",
        )
        items: list[dict[str, Any]] = sorted(json.loads(out or "[]"), key=lambda p: p["number"])
        for item in items:
            item["labels"] = [lbl["name"] for lbl in item.get("labels", [])]
            item["comments"] = [str(c.get("body", "")) for c in item.get("comments", [])]
        return items

    def merged_prs(self, limit: int = 200) -> list[dict[str, Any]]:
        """The latest pull requests merged into main, with their text and merge commit."""
        out = self._gh(
            "pr",
            "list",
            "--state",
            "merged",
            "--base",
            "main",
            "--limit",
            str(limit),
            "--json",
            "number,title,body,headRefName,mergeCommit",
        )
        items: list[dict[str, Any]] = json.loads(out or "[]")
        return items

    def pr(self, number: int) -> dict[str, Any]:
        out = self._gh(
            "pr",
            "view",
            str(number),
            "--json",
            "number,title,state,headRefName,headRefOid,mergeStateStatus",
        )
        data: dict[str, Any] = json.loads(out)
        return data

    def branch_protected(self, branch: str) -> bool:
        """True when GitHub applies a protection rule to the branch."""
        out = self._gh("api", f"repos/{{owner}}/{{repo}}/branches/{branch}", "-q", ".protected")
        return out.strip() == "true"

    def update_branch(self, number: int) -> None:
        """Ask GitHub to merge main into the branch of the pull request (it does it later)."""
        self._gh("api", "-X", "PUT", f"repos/{{owner}}/{{repo}}/pulls/{number}/update-branch")

    def checks(self, commit: str) -> dict[str, str]:
        """Result of every check of a commit, by name ('running' until it ends)."""
        out = self._gh(
            "api",
            f"repos/{{owner}}/{{repo}}/commits/{commit}/check-runs",
            "--paginate",
            "-q",
            '.check_runs[] | [.name, (.conclusion // "running")] | @tsv',
        )
        rows = (line.split("\t") for line in out.splitlines() if "\t" in line)
        return {name: result for name, result in rows}

    def merge_pr(self, number: int) -> None:
        self._gh("pr", "merge", str(number), "--merge", "--delete-branch")

    def pr_comment(self, number: int, body: str) -> None:
        self._gh("pr", "comment", str(number), "--body", body)

    def pr_add_label(self, number: int, label: str) -> None:
        self._gh("pr", "edit", str(number), "--add-label", label)


# --- Claude Code (headless) -------------------------------------------------------


@dataclass
class StageResult:
    ok: bool
    data: dict[str, Any]
    text: str
    cost_usd: float
    duration_ms: int
    num_turns: int
    input_tokens: int
    output_tokens: int
    error: str = ""
    # Full ids of the models that really answered (an alias like "sonnet" changes over time).
    models: tuple[str, ...] = ()


# Flags run_claude relies on: `factory check` verifies the installed CLI still has them.
REQUIRED_CLAUDE_FLAGS = (
    "--output-format",
    "--model",
    "--max-budget-usd",
    "--permission-mode",
    "--no-session-persistence",
    "--json-schema",
    "--allowedTools",
)


@functools.cache
def _version_of(binary: str) -> str:
    try:
        return run([binary, "--version"], check=False, timeout=30).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def claude_version() -> str:
    """Version string of the Claude Code CLI in use ('' when it cannot be read)."""
    return _version_of(claude_bin())


def run_claude(
    prompt: str,
    cwd: Path,
    model: str,
    budget_usd: float,
    tools: tuple[str, ...],
    timeout: int,
    schema: dict[str, Any] | None = None,
) -> StageResult:
    """One non-interactive Claude Code run with fixed model, tools and a hard budget cap."""
    cmd = [
        claude_bin(),
        "-p",
        "--output-format",
        "json",
        "--model",
        model,
        "--max-budget-usd",
        f"{budget_usd:.2f}",
        "--permission-mode",
        "dontAsk",
        "--no-session-persistence",
    ]
    if schema is not None:
        cmd += ["--json-schema", json.dumps(schema)]
    # Variadic flag last: one argv element per tool so patterns with spaces stay intact.
    cmd += ["--allowedTools", *tools]
    started = time.monotonic()
    try:
        proc = run(cmd, cwd=cwd, timeout=timeout, check=False, input_text=prompt)
    except subprocess.TimeoutExpired:
        return StageResult(
            False,
            {},
            "",
            budget_usd,
            timeout * 1000,
            0,
            0,
            0,
            error=f"timeout after {timeout}s (cost counted at cap)",
        )
    elapsed = int((time.monotonic() - started) * 1000)
    try:
        out = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return StageResult(
            False,
            {},
            proc.stdout[-2000:],
            budget_usd,
            elapsed,
            0,
            0,
            0,
            error=f"unparseable output (exit {proc.returncode}): {proc.stderr[-500:]}",
        )
    # modelUsage is per model (includes subagents); fall back to top-level usage.
    in_tok = out_tok = 0
    for mu in (out.get("modelUsage") or {}).values():
        in_tok += (
            int(mu.get("inputTokens", 0))
            + int(mu.get("cacheReadInputTokens", 0))
            + int(mu.get("cacheCreationInputTokens", 0))
        )
        out_tok += int(mu.get("outputTokens", 0))
    if not in_tok and not out_tok:
        usage = out.get("usage") or {}
        in_tok = (
            int(usage.get("input_tokens", 0))
            + int(usage.get("cache_read_input_tokens", 0))
            + int(usage.get("cache_creation_input_tokens", 0))
        )
        out_tok = int(usage.get("output_tokens", 0))
    data: dict[str, Any] = {}
    if schema is not None:
        so = out.get("structured_output")
        if isinstance(so, dict):
            data = so
        else:
            try:
                data = json.loads(out.get("result") or "{}")
            except json.JSONDecodeError:
                data = {}
    is_error = bool(out.get("is_error")) or out.get("subtype") not in (None, "success")
    error = "" if not is_error else f"claude ended with subtype={out.get('subtype')}"
    if schema is not None and not data and not error:
        error = "missing structured output"
    return StageResult(
        ok=not error,
        data=data,
        text=str(out.get("result") or ""),
        cost_usd=float(out.get("total_cost_usd") or 0.0),
        duration_ms=int(out.get("duration_ms") or elapsed),
        num_turns=int(out.get("num_turns") or 0),
        input_tokens=in_tok,
        output_tokens=out_tok,
        error=error,
        models=tuple(sorted(out.get("modelUsage") or {})),
    )


# --- gates & git --------------------------------------------------------------------


@dataclass(frozen=True)
class GateResult:
    command: str
    ok: bool
    output: str
    ms: int


def _start_gate(command: str, cwd: Path, log: Path) -> subprocess.Popen[str]:
    """Start one gate in its own process group, with all its output in `log`."""
    with log.open("w", encoding="utf-8") as out:
        return subprocess.Popen(
            command,
            shell=True,
            cwd=cwd,
            text=True,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )


def run_gates(commands: list[str], cwd: Path, timeout: int) -> list[GateResult]:
    """Run the commands at the same time and wait for all of them.

    One result per command, in the same order. On timeout or interruption nothing survives.
    """
    start = time.monotonic()
    running: dict[int, subprocess.Popen[str]] = {}
    done: dict[int, GateResult] = {}
    with tempfile.TemporaryDirectory() as tmp:
        logs = [Path(tmp) / f"{i}.log" for i in range(len(commands))]
        try:
            for i, command in enumerate(commands):
                running[i] = _start_gate(command, cwd, logs[i])
            while running:
                late = time.monotonic() - start > timeout
                for i, proc in list(running.items()):
                    if proc.poll() is None and not late:
                        continue
                    timed_out = proc.poll() is None
                    if timed_out:
                        _kill_group(proc)
                    text = logs[i].read_text(encoding="utf-8", errors="replace")
                    done[i] = GateResult(
                        commands[i],
                        proc.returncode == 0 and not timed_out,
                        text + (f"\ngates timeout after {timeout}s" if timed_out else ""),
                        int((time.monotonic() - start) * 1000),
                    )
                    del running[i]
                if running:
                    time.sleep(0.05)
        finally:
            for proc in running.values():
                _kill_group(proc)
    return [done[i] for i in range(len(commands))]


def git(cwd: Path, *args: str, check: bool = True) -> str:
    return run(["git", *args], cwd=cwd, check=check).stdout
