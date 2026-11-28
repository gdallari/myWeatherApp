"""Mirror the factory status of issues into a GitHub Project (Projects v2).

The issue labels stay the single source of truth. This module copies them into the project's
built-in "Status" field (the field a Board view uses for its columns), with the dashboard's
columns as options (dashboard.column_of), so the two views always agree. A second single-select
field, "App", holds the repository of each issue in colour, to tell projects apart on the board.

Configured in [project] of factory.toml (owner + number; number = 0 disables it). Every sync is
best effort: a GitHub Project problem is logged and never stops or fails a factory run.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from .config import Config
from .dashboard import column_of
from .runner import FactoryError, gh_bin, run

# Dashboard column -> (option of the status field, colour, description); board order.
STATUS_OF_COLUMN = {
    "waiting": ("Waiting", "GRAY", "Open, not yet handed to the factory"),
    "factory:ready": ("Ready", "BLUE", "Labelled factory:ready"),
    "factory:in-progress": ("In progress", "YELLOW", "The factory is working on it"),
    "factory:needs-human": ("Needs a human", "RED", "Stopped: a person must decide or merge"),
    "factory:pr-open": ("PR open", "PURPLE", "PR opened, checks green, waiting for merge"),
    "factory:rejected": ("Rejected", "ORANGE", "Rejected by the factory"),
    "closed": ("Done", "GREEN", "Closed"),
}
STATUS_OPTIONS = tuple(name for name, _, _ in STATUS_OF_COLUMN.values())
APP_COLOURS = ("YELLOW", "BLUE", "PINK", "PURPLE", "GREEN", "ORANGE", "RED", "GRAY")

Field = tuple[str, dict[str, str]]  # (field id, option name -> option id)


def status_of(issue: dict[str, Any]) -> str:
    """Status option for an issue (labels as names, state OPEN/CLOSED)."""
    column = column_of(issue)
    if column is None:  # closed and never handled by the factory
        return "Done"
    return STATUS_OF_COLUMN[column][0]


def repo_of(issue: dict[str, Any]) -> str:
    """Repository name from an issue URL (https://github.com/<owner>/<repo>/issues/<n>)."""
    parts = str(issue.get("url", "")).split("/")
    return parts[4] if len(parts) > 4 else ""


def _option_inputs(options: list[tuple[str | None, str, str, str]]) -> str:
    """GraphQL literal for single-select options: (id or None, name, colour, description)."""
    items = []
    for oid, name, colour, desc in options:
        id_part = f"id:{json.dumps(oid)}, " if oid else ""
        items.append(
            f"{{{id_part}name:{json.dumps(name)}, color:{colour}, description:{json.dumps(desc)}}}"
        )
    return "[" + ", ".join(items) + "]"


class ProjectSync:
    def __init__(
        self,
        repo: Path,
        owner: str,
        number: int,
        field: str = "Status",
        app_field: str = "App",
        log: Callable[[str], Any] = print,
    ) -> None:
        self.repo = repo
        self.owner = owner
        self.number = number
        self.field = field
        self.app_field = app_field
        self.log = log
        self._project: tuple[str, dict[str, Field]] | None = None

    @classmethod
    def from_config(cls, cfg: Config, repo: Path, log: Callable[[str], Any] = print) -> ProjectSync:
        p = cfg.raw.get("project", {})
        return cls(
            repo,
            str(p.get("owner", "")),
            int(p.get("number", 0)),
            str(p.get("field", "Status")),
            str(p.get("app_field", "App")),
            log,
        )

    @property
    def enabled(self) -> bool:
        return bool(self.owner) and self.number > 0

    # --- gh helpers -------------------------------------------------------------------
    def _gh(self, *args: str) -> Any:
        out = run([gh_bin(), *args, "--format", "json"], cwd=self.repo).stdout
        return json.loads(out) if out.strip() else {}

    def _graphql(self, query: str) -> Any:
        out = run([gh_bin(), "api", "graphql", "-f", f"query={query}"], cwd=self.repo).stdout
        return json.loads(out) if out.strip() else {}

    def _ids(self, refresh: bool = False) -> tuple[str, dict[str, Field]]:
        """(project id, field name -> (field id, option name -> option id)), read once."""
        if self._project is None or refresh:
            proj = self._gh("project", "view", str(self.number), "--owner", self.owner)
            fields = self._gh("project", "field-list", str(self.number), "--owner", self.owner)
            by_name = {
                f["name"]: (f["id"], {o["name"]: o["id"] for o in f.get("options", [])})
                for f in fields.get("fields", [])
            }
            self._project = (proj["id"], by_name)
        return self._project

    def _set(self, item_id: str, field: Field, option: str) -> None:
        project_id, _ = self._ids()
        field_id, options = field
        run(
            [
                gh_bin(),
                "project",
                "item-edit",
                "--id",
                item_id,
                "--project-id",
                project_id,
                "--field-id",
                field_id,
                "--single-select-option-id",
                options[option],
            ],
            cwd=self.repo,
        )

    # --- setup ------------------------------------------------------------------------
    def prepare_status_field(self) -> None:
        """Give the built-in Status field the factory columns, in colour (board columns)."""
        _, fields = self._ids(refresh=True)
        field_id, current = fields[self.field]
        opts = [(current.get(n), n, c, d) for n, c, d in STATUS_OF_COLUMN.values()]
        self._graphql(
            "mutation { updateProjectV2Field(input:{fieldId:"
            f"{json.dumps(field_id)}, singleSelectOptions:{_option_inputs(opts)}}}) "
            "{ clientMutationId } }"
        )

    def ensure_app_option(self, repo_name: str, description: str = "") -> None:
        """Create the App field, or add this repository to it, keeping existing options."""
        project_id, fields = self._ids(refresh=True)
        if self.app_field not in fields:
            opts = [(None, repo_name, APP_COLOURS[0], description)]
            self._graphql(
                "mutation { createProjectV2Field(input:{projectId:"
                f"{json.dumps(project_id)}, dataType:SINGLE_SELECT, "
                f"name:{json.dumps(self.app_field)}, singleSelectOptions:{_option_inputs(opts)}}}) "
                "{ clientMutationId } }"
            )
        else:
            field_id, current = fields[self.app_field]
            if repo_name in current:
                return
            names = [*current, repo_name]
            data = self._graphql(
                "query { node(id:"
                f"{json.dumps(field_id)}) "
                "{ ... on ProjectV2SingleSelectField { options { id name color description } } } }"
            )
            existing = data.get("data", {}).get("node", {}).get("options", [])
            opts = [(o["id"], o["name"], o["color"], o["description"]) for o in existing]
            opts.append(
                (None, repo_name, APP_COLOURS[(len(names) - 1) % len(APP_COLOURS)], description)
            )
            self._graphql(
                "mutation { updateProjectV2Field(input:{fieldId:"
                f"{json.dumps(field_id)}, singleSelectOptions:{_option_inputs(opts)}}}) "
                "{ clientMutationId } }"
            )
        self._ids(refresh=True)

    # --- sync -------------------------------------------------------------------------
    def sync(self, issue: dict[str, Any]) -> str | None:
        """Add the issue to the project (no-op if already there), set its status and app."""
        if not self.enabled:
            return None
        status = status_of(issue)
        try:
            _, fields = self._ids()
            item = self._gh(
                "project",
                "item-add",
                str(self.number),
                "--owner",
                self.owner,
                "--url",
                issue["url"],
            )
            self._set(item["id"], fields[self.field], status)
            app = fields.get(self.app_field)
            repo_name = repo_of(issue)
            if app and repo_name in app[1]:
                self._set(item["id"], app, repo_name)
            return status
        except (FactoryError, OSError, KeyError, ValueError) as err:
            first = str(err).splitlines()[0] if str(err) else type(err).__name__
            self.log(f"  [project] could not sync #{issue.get('number')}: {first}")
            return None

    def sync_number(self, number: int) -> str | None:
        if not self.enabled:
            return None
        try:
            out = run(
                [gh_bin(), "issue", "view", str(number), "--json", "number,labels,state,url"],
                cwd=self.repo,
            ).stdout
        except (FactoryError, OSError) as err:
            self.log(f"  [project] could not read #{number}: {err}")
            return None
        issue: dict[str, Any] = json.loads(out)
        issue["labels"] = [lbl["name"] for lbl in issue.get("labels", [])]
        return self.sync(issue)

    def sync_all(self, issues: Iterable[dict[str, Any]]) -> dict[str, int]:
        """Sync many issues; returns how many ended up in each status."""
        counts: dict[str, int] = {}
        for issue in issues:
            status = self.sync(issue)
            if status:
                counts[status] = counts.get(status, 0) + 1
        return counts
