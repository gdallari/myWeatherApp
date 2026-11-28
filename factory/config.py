"""Load factory.toml and answer budget questions deterministically."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

RISKS = ("low", "medium", "high")
FACTORY_DIR = Path(__file__).resolve().parent


def _per_risk(value: Any, risk: str) -> Any:
    """A stage setting is either a scalar or a {low, medium, high} table."""
    if isinstance(value, dict):
        return value[risk]
    return value


@dataclass(frozen=True)
class StageSpec:
    name: str
    model: str
    budget_usd: float
    tools: tuple[str, ...]


@dataclass(frozen=True)
class Config:
    raw: dict[str, Any]
    path: Path

    @classmethod
    def load(cls, path: str | os.PathLike[str] | None = None) -> Config:
        p = Path(path or os.environ.get("FACTORY_CONFIG") or FACTORY_DIR / "factory.toml")
        with p.open("rb") as fh:
            raw = tomllib.load(fh)
        cfg = cls(raw=raw, path=p)
        cfg.validate()
        return cfg

    # --- accessors -----------------------------------------------------------
    @property
    def limits(self) -> dict[str, Any]:
        return dict(self.raw["limits"])

    @property
    def gates_setup(self) -> str:
        """Command that runs alone before the gates ('' = none)."""
        return str(self.raw["gates"].get("setup", ""))

    @property
    def gates_commands(self) -> list[str]:
        return [str(c) for c in self.raw["gates"]["commands"]]

    @property
    def feedback_tail_lines(self) -> int:
        return int(self.raw["gates"].get("feedback_tail_lines", 150))

    @property
    def protected_paths(self) -> list[str]:
        return list(self.raw["guards"]["protected_paths"])

    @property
    def sensitive_paths(self) -> list[str]:
        return list(self.raw["guards"].get("sensitive_paths", []))

    @property
    def append_only_paths(self) -> list[str]:
        """Folders where files can be added but never edited or deleted (schema migrations)."""
        return [str(p) for p in self.raw["guards"].get("append_only_paths", [])]

    @property
    def secret_scan_exclude(self) -> list[str]:
        """Paths the search for credentials skips (false positives, decided by a person)."""
        return [str(p) for p in self.raw["guards"].get("secret_scan_exclude", [])]

    @property
    def export_dir(self) -> str:
        """Where the registers are copied after every drain ([audit] export_dir, '' = nowhere).
        FACTORY_EXPORT_DIR wins: the folder is usually different on each machine."""
        return os.environ.get("FACTORY_EXPORT_DIR") or str(
            self.raw.get("audit", {}).get("export_dir", "")
        )

    @property
    def billing_mode(self) -> str:
        return str(self.raw.get("billing", {}).get("mode", "subscription"))

    @property
    def frontend_port(self) -> int:
        """Port of the app's web dev server ([app] in factory.toml, default 5173)."""
        return int(self.raw.get("app", {}).get("frontend_port", 5173))

    @property
    def backend_port(self) -> int:
        """Port of the app's API dev server ([app] in factory.toml, default 8000)."""
        return int(self.raw.get("app", {}).get("backend_port", 8000))

    def stage(self, name: str, risk: str = "low") -> StageSpec:
        s = self.raw["stages"][name]
        return StageSpec(
            name=name,
            model=str(_per_risk(s["model"], risk)),
            budget_usd=float(_per_risk(s["budget_usd"], risk)),
            tools=tuple(s["tools"]),
        )

    # --- budget maths ----------------------------------------------------------
    @property
    def overshoot(self) -> float:
        return float(self.limits.get("per_run_overshoot_usd", 0.0))

    def worst_case_after_intake(self, risk: str) -> float:
        """Maximum spend for one issue once intake is done: every cap hit, every retry used,
        every run overshooting by one turn."""
        lim = self.limits
        o = self.overshoot
        fix = self.stage("fix", risk).budget_usd + o
        fixes_per_round = int(lim["max_fix_attempts"])
        rounds = int(lim["max_review_rounds"])
        total = self.stage("implement", risk).budget_usd + o
        total += fix * fixes_per_round
        total += (self.stage("review", risk).budget_usd + o) * (rounds + 1)
        total += fix * rounds * (1 + fixes_per_round)
        total += self.stage("validate", risk).budget_usd + o
        return round(total, 2)

    def worst_case_issue(self, risk: str) -> float:
        return round(
            self.stage("intake").budget_usd + self.overshoot + self.worst_case_after_intake(risk), 2
        )

    def validate(self) -> None:
        for key in ("limits", "gates", "guards", "stages"):
            if key not in self.raw:
                raise ValueError(f"factory.toml: missing [{key}]")
        if not self.raw["gates"].get("commands"):
            raise ValueError("factory.toml: [gates] commands must list at least one command")
        for name in ("intake", "implement", "fix", "review", "validate"):
            if name not in self.raw["stages"]:
                raise ValueError(f"factory.toml: missing [stages.{name}]")
            for risk in RISKS:
                spec = self.stage(name, risk)
                if spec.budget_usd <= 0:
                    raise ValueError(f"stage {name}/{risk}: budget_usd must be > 0")
        parallel = self.limits.get("max_parallel", 1)
        if not isinstance(parallel, int) or isinstance(parallel, bool) or parallel < 1:
            raise ValueError("factory.toml: [limits] max_parallel must be a whole number >= 1")
        if float(self.limits["daily_budget_usd"]) < self.worst_case_issue("low"):
            raise ValueError(
                "daily_budget_usd is lower than the worst case of a single low-risk issue"
            )
