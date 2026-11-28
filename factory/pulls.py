"""Open pull requests kept in line with main, and merged one at a time. No LLM in here.

`sync` (every drain starts with it): a pull request of the factory that main has left behind is
updated, i.e. GitHub merges main into its branch and the CI runs again; one that conflicts with
main is handed to a person. It never merges. Right after a merge GitHub has not worked
out the state of the other pull requests yet: sync waits for it, and says so when it
gives up.

`merge` (a person starts it, e.g. `make deps-merge`): each pull request is updated when it is
behind, must be green again, and is then merged; the first one that is not stops the others.
The issue of a merged pull request of the factory gets the label factory:done.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any, Protocol

from .runner import FactoryError

FACTORY_BRANCH = "factory/issue-"
DEPENDABOT_BRANCH = "dependabot/"
# First words of the comment that hands a conflict to a person: written once per pull request.
CONFLICT_MARK = "**Software factory** – conflitto con `main`"
CONFLICT_TEXT = (
    f"{CONFLICT_MARK}\n\n"
    "Un'altra modifica unita su `main` tocca le stesse righe: questa PR non si può più "
    "riallineare da sola. Risolvi il conflitto su questo ramo, oppure chiudi la PR e rimetti "
    "`factory:ready` sulla issue: la factory la rifà partendo dal `main` di adesso."
)
# Check results that do not stop a merge.
PASSING = ("success", "skipped", "neutral", "running")
POLL_SECONDS = 10.0
TIMEOUT_SECONDS = 1800.0
# How long sync waits for GitHub to work out the state of a pull request.
SETTLE_SECONDS = 60.0
# Answer of merge_one for a pull request somebody already merged: nothing to do, not a
# failure.
ALREADY_MERGED = "è già unita"
# State of an issue whose pull request has been merged, and the states it replaces.
DONE_LABEL = "factory:done"
BEFORE_DONE = ["factory:pr-open", "factory:needs-human"]


class Hub(Protocol):
    """What this module needs from runner.GitHub."""

    def open_prs(self) -> list[dict[str, Any]]: ...
    def pr(self, number: int) -> dict[str, Any]: ...
    def update_branch(self, number: int) -> None: ...
    def checks(self, commit: str) -> dict[str, str]: ...
    def merge_pr(self, number: int) -> None: ...
    def pr_comment(self, number: int, body: str) -> None: ...
    def pr_add_label(self, number: int, label: str) -> None: ...
    def set_state(self, number: int, add: list[str], remove: list[str]) -> None: ...


def settled_state(
    gh: Hub, pr: dict[str, Any], sleep: Callable[[float], None], settle: float
) -> str:
    """The merge state of a pull request, read again while GitHub still answers UNKNOWN."""
    state = str(pr["mergeStateStatus"])
    waited = 0.0
    while state == "UNKNOWN" and waited < settle:
        sleep(POLL_SECONDS)
        waited += POLL_SECONDS
        state = str(gh.pr(int(pr["number"]))["mergeStateStatus"])
    return state


def sync(
    gh: Hub,
    log: Callable[[str], None] = print,
    sleep: Callable[[float], None] = time.sleep,
    settle: float = SETTLE_SECONDS,
) -> dict[str, list[int]]:
    """Update the factory's pull requests that are behind main; flag the ones in conflict.
    `unknown` = the ones whose state GitHub had not worked out in time: run sync again."""
    done: dict[str, list[int]] = {"updated": [], "conflict": [], "unknown": []}
    for pr in gh.open_prs():
        if not str(pr["headRefName"]).startswith(FACTORY_BRANCH):
            continue
        number = int(pr["number"])
        state = settled_state(gh, pr, sleep, settle)
        if state == "UNKNOWN":
            done["unknown"].append(number)
            log(f"PR #{number}: GitHub non ha ancora calcolato lo stato, rilancia il comando")
        elif state == "BEHIND":
            gh.update_branch(number)
            done["updated"].append(number)
            log(f"PR #{number}: riallineata a main, la CI riparte")
        elif state == "DIRTY":
            done["conflict"].append(number)
            if any(c.startswith(CONFLICT_MARK) for c in pr["comments"]):
                continue
            if "factory:needs-human" not in pr["labels"]:
                gh.pr_add_label(number, "factory:needs-human")
            gh.pr_comment(number, CONFLICT_TEXT)
            log(f"PR #{number}: in conflitto con main, serve una persona")
    return done


def merge_one(
    gh: Hub,
    number: int,
    log: Callable[[str], None] = print,
    sleep: Callable[[float], None] = time.sleep,
    timeout: float = TIMEOUT_SECONDS,
) -> str:
    """Merge one pull request once GitHub says it can be merged. '' when merged, else why not
    (ALREADY_MERGED when there was nothing left to do).

    GitHub updates a branch some time after it is asked to, and starts the checks of the new
    commit some time after that: every step is read again from GitHub, never assumed.
    """
    asked: set[str] = set()
    waited = 0.0
    while True:
        pr = gh.pr(number)
        state = pr["mergeStateStatus"]
        if pr["state"] == "MERGED":
            return ALREADY_MERGED
        if pr["state"] != "OPEN":
            return "è chiusa senza essere stata unita"
        if state == "CLEAN":
            gh.merge_pr(number)
            return ""
        if state == "DIRTY":
            return "è in conflitto con main"
        if state == "BEHIND":
            if pr["headRefOid"] not in asked:
                asked.add(pr["headRefOid"])
                gh.update_branch(number)
                log(f"PR #{number}: riallineata a main, aspetto i controlli")
        elif state != "UNKNOWN":
            checks = gh.checks(pr["headRefOid"])
            if bad := sorted(name for name, result in checks.items() if result not in PASSING):
                return "ha controlli non verdi: " + ", ".join(bad)
        if waited >= timeout:
            return (
                f"dopo {timeout / 60:.0f} minuti è ancora nello stato {state} "
                "(controlli non finiti, oppure manca un'approvazione)"
            )
        sleep(POLL_SECONDS)
        waited += POLL_SECONDS


def mark_done(gh: Hub, number: int, log: Callable[[str], None]) -> None:
    """Label the issue of a merged pull request of the factory as done. Best effort: the
    merge has already happened, a label that cannot be written is said and nothing more."""
    issue = str(gh.pr(number)["headRefName"]).removeprefix(FACTORY_BRANCH)
    if not issue.isdigit():
        return
    try:
        gh.set_state(int(issue), add=[DONE_LABEL], remove=BEFORE_DONE)
    except FactoryError:
        log(f"Issue #{issue}: label {DONE_LABEL} non messa. Crea le label con: make labels")


def merge(
    gh: Hub,
    numbers: list[int],
    log: Callable[[str], None] = print,
    sleep: Callable[[float], None] = time.sleep,
    timeout: float = TIMEOUT_SECONDS,
) -> int:
    """Merge the pull requests in the order given; with no number, the open ones of Dependabot.
    Stops at the first that cannot be merged. Exit code: 0 all merged, 1 stopped."""
    if not numbers:
        numbers = [
            int(pr["number"])
            for pr in gh.open_prs()
            if str(pr["headRefName"]).startswith(DEPENDABOT_BRANCH)
        ]
        if not numbers:
            log("Nessuna PR di Dependabot aperta.")
            return 0
    for position, number in enumerate(numbers):
        why = merge_one(gh, number, log, sleep, timeout)
        if why and why != ALREADY_MERGED:
            left = ", ".join(f"#{n}" for n in numbers[position:])
            log(f"PR #{number} non unita: {why}. Mi fermo; non unite: {left}.")
            return 1
        log(f"PR #{number}: era già unita" if why else f"PR #{number}: unita")
        mark_done(gh, number, log)
    return 0
