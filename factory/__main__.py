"""CLI: python -m factory {check|budget|run N|next|report|export-logs|dora|dashboard|...}"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import dashboard, dora, export, pulls, release_notes, waiting
from .config import FACTORY_DIR, RISKS, Config
from .dispatcher import RISK_LABELS, STATE_LABELS, Dispatcher
from .init import init
from .ledger import Ledger
from .project import STATUS_OPTIONS, ProjectSync
from .runner import (
    REQUIRED_CLAUDE_FLAGS,
    FactoryError,
    GitHub,
    claude_bin,
    claude_version,
    gh_bin,
    git,
    run,
)


def repo_root() -> Path:
    out = subprocess.run(["git", "rev-parse", "--show-toplevel"], text=True, capture_output=True)
    if out.returncode != 0:
        sys.exit("Esegui il comando dentro il repository git.")
    return Path(out.stdout.strip())


def cmd_budget(cfg: Config, ledger: Ledger) -> None:
    lim = cfg.limits
    print(
        f"Billing: {cfg.billing_mode}  |  budget giornaliero: {lim['daily_budget_usd']:.2f} USD"
        f"  |  speso oggi: {ledger.spent_today():.2f}"
    )
    print(f"Margine per run (overshoot ultimo turno): {cfg.overshoot:.2f} USD\n")
    print(f"{'rischio':<8} {'caso peggiore/issue':>20}   modelli (implement/review)")
    for r in RISKS:
        note = (
            ""
            if r != "high" or lim.get("allow_high_risk")
            else "  (bloccato: allow_high_risk=false)"
        )
        print(
            f"{r:<8} {cfg.worst_case_issue(r):>17.2f} USD   "
            f"{cfg.stage('implement', r).model}/{cfg.stage('review', r).model}{note}"
        )


def git_identity_missing(root: Path) -> list[str]:
    """The git settings every commit needs and this repository does not have."""
    keys = ("user.name", "user.email")
    return [key for key in keys if not git(root, "config", key, check=False).strip()]


def protection_line(gh: GitHub) -> str:
    """A warning, not a failure: some GitHub plans cannot protect a private repository."""
    try:
        protected = gh.branch_protected("main")
    except FactoryError:
        return "  !!   non riesco a leggere se main è protetto"
    if protected:
        return "  OK   main protetto"
    return (
        "  !!   main non è protetto: una PR può essere unita senza essere aggiornata a main"
        "  -> make protect-main"
    )


def cmd_check(cfg: Config, root: Path) -> int:
    ok = True

    def item(cond: bool, msg: str, hint: str = "") -> None:
        nonlocal ok
        ok &= cond
        print(
            ("  OK   " if cond else "  KO   ") + msg + ("" if cond or not hint else f"  -> {hint}")
        )

    print("Prerequisiti software factory")
    item(
        shutil.which(claude_bin()) is not None,
        "Claude Code CLI installato",
        "npm i -g @anthropic-ai/claude-code",
    )
    help_text = (
        subprocess.run([claude_bin(), "--help"], capture_output=True, text=True).stdout
        if shutil.which(claude_bin())
        else ""
    )
    missing_flags = [f for f in REQUIRED_CLAUDE_FLAGS if f not in help_text]
    item(
        not missing_flags,
        f"Claude Code CLI ({claude_version() or 'versione ignota'}) ha i flag usati dalla factory",
        "aggiorna la CLI; mancano: " + ", ".join(missing_flags),
    )
    item(shutil.which(gh_bin()) is not None, "GitHub CLI installato", "https://cli.github.com")
    auth = subprocess.run([gh_bin(), "auth", "status"], capture_output=True, text=True)
    item(auth.returncode == 0, "gh autenticato", "gh auth login")
    remote = subprocess.run(
        ["git", "remote", "get-url", "origin"], cwd=root, capture_output=True, text=True
    )
    item(remote.returncode == 0, "remote 'origin' configurato", "git remote add origin ...")
    # Without them the first commit of the factory fails, after the builder has been paid.
    for key in git_identity_missing(root):
        item(False, f"git {key} impostato", f'git config {key} "..."')
    if auth.returncode == 0 and remote.returncode == 0:
        print(protection_line(GitHub(root)))
        lbl = subprocess.run(
            [gh_bin(), "label", "list", "--limit", "100", "--json", "name", "-q", ".[].name"],
            cwd=root,
            capture_output=True,
            text=True,
        )
        have = set(lbl.stdout.split())
        missing = [x for x in STATE_LABELS + RISK_LABELS if x not in have]
        item(not missing, "label factory presenti", "make labels")
    item(
        (root / "MISSION.md").read_text().count("TODO") == 0
        if (root / "MISSION.md").exists()
        else False,
        "MISSION.md compilata (nessun TODO)",
        "completa MISSION.md",
    )
    print(f"  OK   config valida: {cfg.path}")
    return 0 if ok else 1


# Exit codes of `factory run`: the parallel drain reads them to know how each issue ended.
EXIT_PR_OPEN = 0
EXIT_OTHER = 2
EXIT_BUDGET = 3
# Seconds between two looks at the running issues in a parallel drain.
DRAIN_POLL_SECONDS = 1.0


def exit_code(label: str) -> int:
    if label == "factory:pr-open":
        return EXIT_PR_OPEN
    return EXIT_BUDGET if label == "factory:ready" else EXIT_OTHER


def start_worker(d: Dispatcher, number: int, logs: Path) -> subprocess.Popen[bytes]:
    """One issue in its own dispatcher process, with all its output in logs/issue-N.log."""
    env = {
        **os.environ,
        "FACTORY_CONFIG": str(d.cfg.path),
        "PYTHONPATH": os.pathsep.join(
            [str(FACTORY_DIR.parent), *filter(None, [os.environ.get("PYTHONPATH")])]
        ),
    }
    with (logs / f"issue-{number}.log").open("w", encoding="utf-8") as out:
        return subprocess.Popen(
            [sys.executable, "-m", "factory", "run", str(number)],
            cwd=d.repo,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=subprocess.STDOUT,
        )


def drain_parallel(d: Dispatcher, jobs: int) -> int:
    """Like the drain below, with up to `jobs` issues at the same time, each in its own
    process, worktree and run slot. A budget stop lets the running issues end and starts no
    other one."""
    logs = d.repo / ".factory" / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    started: list[int] = []
    running: dict[int, subprocess.Popen[bytes]] = {}
    budget_stop = False
    outcome = {EXIT_PR_OPEN: "PR aperta", EXIT_BUDGET: "budget giornaliero insufficiente"}
    try:
        while True:
            for number, proc in list(running.items()):
                code = proc.poll()
                if code is None:
                    continue
                del running[number]
                budget_stop |= code == EXIT_BUDGET
                result = outcome.get(code, "serve una persona")
                print(f"#{number}: {result} (log: {logs / f'issue-{number}.log'})")
            ready: list[int] = []
            if not budget_stop and len(running) < jobs:
                ready = [n for n in d.gh.ready_issues() if n not in started]
                for number in ready[: jobs - len(running)]:
                    started.append(number)
                    running[number] = start_worker(d, number, logs)
                    print(f"#{number}: avviata")
            if not running and (budget_stop or not ready):
                break
            time.sleep(DRAIN_POLL_SECONDS)
    except BaseException:
        # Ctrl+C reaches the workers too: wait for them to label their issues before leaving.
        for proc in running.values():
            proc.wait()
        raise
    if budget_stop:
        print(f"Budget giornaliero esaurito dopo {len(started)} issue avviate: mi fermo.")
        return 2
    print(f"Coda vuota: {len(started)} issue lavorate.")
    return 0


def cmd_drain(d: Dispatcher) -> int:
    """Run the ready issues oldest first, each at most once, until none is left or the daily
    budget stops a start (the issue then stays factory:ready for tomorrow).
    With max_parallel > 1 in factory.toml, that many issues run at the same time."""
    jobs = int(d.cfg.limits.get("max_parallel", 1))
    # First the pull requests already open: the ones main has left behind are updated, so
    # they are mergeable when a person looks at them. A failure here never stops the drain.
    try:
        pulls.sync(d.gh)
    except FactoryError as err:
        print(f"Riallineamento delle PR non riuscito (la coda parte lo stesso): {err}")
    if jobs > 1:
        return drain_parallel(d, jobs)
    done: list[int] = []
    while True:
        ready = [n for n in d.gh.ready_issues() if n not in done]
        if not ready:
            print(f"Coda vuota: {len(done)} issue lavorate.")
            return 0
        done.append(ready[0])
        if d.run_issue(ready[0]) == "factory:ready":
            print(f"Budget giornaliero esaurito dopo {len(done) - 1} issue: mi fermo.")
            return 2


def cmd_waiting(root: Path, args: argparse.Namespace) -> int:
    if args.action == "set":
        item = waiting.add_request(root, args.what, args.link)
        print(f"Waiting #{item.id}: {item.what}")
    elif args.action == "clear":
        print(f"Cleared {waiting.clear_requests(root, args.id)} request(s).")
    else:
        items = waiting.read_requests(root)
        for i in items:
            print(f"#{i.id}  {i.since}  {i.what}  {i.link}".rstrip())
        if not items:
            print("Nothing is waiting.")
    return 0


def cmd_project(cfg: Config, root: Path, args: argparse.Namespace) -> int:
    """GitHub Project mirror of the factory status ([project] in factory.toml)."""
    if args.action == "setup":
        made = json.loads(
            run(
                [
                    gh_bin(),
                    "project",
                    "create",
                    "--owner",
                    args.owner,
                    "--title",
                    args.title,
                    "--format",
                    "json",
                ],
                cwd=root,
            ).stdout
        )
        number = str(made["number"])
        # The built-in Status field gets the factory columns: a Board view uses it as columns.
        ProjectSync(root, args.owner, int(number)).prepare_status_field()
        print(f"Project #{number} created: {made.get('url', '')}")
        print("Status columns: " + ", ".join(STATUS_OPTIONS))
        print(f'Put in factory.toml:  [project] owner = "{args.owner}"  number = {number}')
        return 0
    sync = ProjectSync.from_config(cfg, root)
    if not sync.enabled:
        print("No project configured: set owner and number in [project] of factory.toml.")
        return 1
    if args.action == "link":
        info = json.loads(
            run(
                [gh_bin(), "repo", "view", "--json", "nameWithOwner,name,description"], cwd=root
            ).stdout
        )
        repo = info["nameWithOwner"]
        run(
            [gh_bin(), "project", "link", str(sync.number), "--owner", sync.owner, "--repo", repo],
            cwd=root,
        )
        # Coloured "App" option for this repository, shown on every card of the board.
        sync.ensure_app_option(info["name"], info.get("description") or "")
        print(f"Linked {repo} to project #{sync.number} (App option '{info['name']}').")
        return 0
    counts = sync.sync_all(GitHub(root).all_issues())
    print("Synced: " + (", ".join(f"{k} {v}" for k, v in counts.items()) or "nothing"))
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="factory", description="Software factory deterministica")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check", help="verifica i prerequisiti")
    ini = sub.add_parser("init", help="primo avvio di un progetto nato dal template")
    ini.add_argument("--frontend-port", type=int, help="porta del frontend (es. 5174)")
    ini.add_argument("--backend-port", type=int, help="porta del backend (es. 8001)")
    ini.add_argument("--protect", action="store_true", help="proteggi anche il branch main")
    sub.add_parser("budget", help="caso peggiore di costo per issue")
    r = sub.add_parser("run", help="esegui una issue")
    r.add_argument("issue", type=int)
    sub.add_parser("next", help="esegui la issue factory:ready più vecchia")
    sub.add_parser("drain", help="esegui tutte le issue factory:ready, finché c'è budget")
    sub.add_parser("sync", help="riallinea a main le PR della factory rimaste indietro")
    mg = sub.add_parser("merge-prs", help="unisci le PR indicate (senza numeri: Dependabot)")
    mg.add_argument("numbers", type=int, nargs="*", help="numeri delle PR, nell'ordine di merge")
    sub.add_parser(
        "release-notes", help="cosa ha costruito la factory dall'ultima versione, e a che costo"
    )
    sub.add_parser("report", help="report costi/tempi dal ledger")
    ex = sub.add_parser("export-logs", help="copia i registri fuori da questa macchina")
    ex.add_argument("--to", default="", help="cartella di destinazione (default: export_dir)")
    ex.add_argument("--verify", action="store_true", help="controlla le copie già scritte")
    dr = sub.add_parser("dora", help="metriche di consegna (DORA) da deploy e incidenti su GitHub")
    dr.add_argument("--days", type=int, default=90, help="periodo in giorni")
    dsh = sub.add_parser("dashboard", help="HTML dashboard: costs, runs, issue status")
    dsh.add_argument("--serve", action="store_true", help="local server, refreshes itself")
    dsh.add_argument("--port", type=int, default=8765)
    dsh.add_argument("--refresh", type=int, default=30, help="seconds between refreshes")
    dsh.add_argument("--no-github", action="store_true", help="ledger only, do not read issues")
    wt = sub.add_parser("waiting", help="what is waiting for a person (shown on the dashboard)")
    wsub = wt.add_subparsers(dest="action", required=True)
    ws = wsub.add_parser("set", help="add a request for the person")
    ws.add_argument("what", help="what the person must do, e.g. 'Merge PR #23'")
    ws.add_argument("--link", default="", help="where to do it (URL)")
    wc = wsub.add_parser("clear", help="remove all requests, or one with --id")
    wc.add_argument("--id", type=int, default=None)
    wsub.add_parser("show", help="list the current requests")
    pj = sub.add_parser("project", help="mirror the factory status into a GitHub Project")
    psub = pj.add_subparsers(dest="action", required=True)
    pset = psub.add_parser("setup", help="create the project and its status field (once)")
    pset.add_argument("--owner", required=True, help="user or organisation owning the project")
    pset.add_argument("--title", default="Software Factory")
    psub.add_parser("link", help="link this repository to the configured project")
    psub.add_parser("sync", help="add every issue and set its status from the labels")
    args = p.parse_args(argv)

    root = repo_root()
    cfg = Config.load()
    ledger = Ledger(root / ".factory" / "ledger.jsonl")
    if args.cmd == "budget":
        cmd_budget(cfg, ledger)
        return 0
    if args.cmd == "report":
        print(ledger.report())
        print("\n" + Ledger(ledger.path.with_name("runs.jsonl")).outcomes())
        return 0
    if args.cmd == "export-logs":
        return export.main(root / ".factory", args.to or cfg.export_dir, args.verify)
    if args.cmd == "sync":
        done = pulls.sync(GitHub(root))
        print(f"PR riallineate: {len(done['updated'])}, in conflitto: {len(done['conflict'])}")
        if done["unknown"]:
            print(f"Stato non ancora calcolato da GitHub: {len(done['unknown'])}. Rilancia.")
        return 0
    if args.cmd == "merge-prs":
        return pulls.merge(GitHub(root), args.numbers)
    if args.cmd == "release-notes":
        unit = "USD equivalenti (abbonamento)" if cfg.billing_mode == "subscription" else "USD"
        print(
            release_notes.section(
                GitHub(root).merged_prs(), release_notes.commits_since_last_version(root), unit
            )
        )
        return 0
    if args.cmd == "dora":
        print(dora.main(root, args.days))
        return 0
    if args.cmd == "check":
        return cmd_check(cfg, root)
    if args.cmd == "init":
        failed = init(root, args.frontend_port, args.backend_port, args.protect)
        # The ports may have changed: check against the configuration as it is now.
        return 1 if cmd_check(Config.load(), root) or failed else 0
    if args.cmd == "waiting":
        return cmd_waiting(root, args)
    if args.cmd == "project":
        return cmd_project(cfg, root, args)
    if args.cmd == "dashboard":
        if args.serve:
            dashboard.serve(root, cfg, args.port, not args.no_github, args.refresh)
        else:
            out = dashboard.write(root, cfg, not args.no_github)
            print(f"Dashboard written to {out}")
        return 0
    d = Dispatcher(root, cfg, ledger)
    if args.cmd == "drain":
        code = cmd_drain(d)
        # The registers of this drain leave the machine; a failed copy never changes the result.
        if cfg.export_dir:
            export.main(root / ".factory", cfg.export_dir, check=False)
        return code
    if args.cmd == "next":
        ready = d.gh.ready_issues()
        if not ready:
            print("Nessuna issue con label factory:ready.")
            return 0
        number = ready[0]
    else:
        number = args.issue
    return exit_code(d.run_issue(number))


if __name__ == "__main__":
    raise SystemExit(main())
