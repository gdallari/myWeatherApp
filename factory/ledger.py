"""Append-only cost ledger (JSON lines). Source of truth for 'how much did this cost'."""

from __future__ import annotations

import json
import os
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def default_path() -> Path:
    return Path(os.environ.get("FACTORY_LEDGER", ".factory/ledger.jsonl"))


class Ledger:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or default_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def append(self, entry: dict[str, Any]) -> None:
        entry = {"ts": datetime.now(UTC).isoformat(timespec="seconds"), **entry}
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def entries(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        out = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                out.append(json.loads(line))
        return out

    def spent_today(self) -> float:
        today = datetime.now(UTC).date().isoformat()
        return round(
            sum(float(e.get("cost_usd", 0)) for e in self.entries() if e["ts"].startswith(today)),
            4,
        )

    def spent_on_run(self, run_id: str) -> float:
        return round(
            sum(float(e.get("cost_usd", 0)) for e in self.entries() if e.get("run_id") == run_id),
            4,
        )

    def spent_on_issue(self, issue: int, run_id: str | None = None) -> float:
        return round(
            sum(
                float(e.get("cost_usd", 0))
                for e in self.entries()
                if e.get("issue") == issue and (run_id is None or e.get("run_id") == run_id)
            ),
            4,
        )

    def outcomes(self) -> str:
        """Summary of a runs.jsonl file: how many runs ended with each label."""
        counts: dict[str, int] = defaultdict(int)
        for e in self.entries():
            counts[str(e.get("outcome"))] += 1
        if not counts:
            return "Esiti: nessun run registrato."
        total = sum(counts.values())
        rows = [f"  {label:<22} {n:>4}  {n / total:>4.0%}" for label, n in sorted(counts.items())]
        return "\n".join([f"Esiti ({total} run):", *rows])

    def report(self) -> str:
        rows = self.entries()
        if not rows:
            return "Ledger vuoto: nessuna esecuzione registrata."
        by_issue: dict[int, dict[str, float]] = defaultdict(
            lambda: {"cost": 0.0, "ms": 0.0, "stages": 0, "in": 0, "out": 0}
        )
        by_stage: dict[str, list[float]] = defaultdict(list)
        by_day: dict[str, float] = defaultdict(float)
        for e in rows:
            agg = by_issue[int(e.get("issue", 0))]
            agg["cost"] += float(e.get("cost_usd", 0))
            agg["ms"] += float(e.get("duration_ms", 0))
            agg["stages"] += 1
            agg["in"] += int(e.get("input_tokens", 0))
            agg["out"] += int(e.get("output_tokens", 0))
            by_stage[str(e.get("stage"))].append(float(e.get("cost_usd", 0)))
            by_day[e["ts"][:10]] += float(e.get("cost_usd", 0))
        lines = [
            "Per issue:",
            f"{'issue':>6} {'USD':>8} {'min':>6} {'stages':>6} {'tok in':>9} {'tok out':>9}",
        ]
        for issue, a in sorted(by_issue.items()):
            lines.append(
                f"{issue:>6} {a['cost']:>8.2f} {a['ms'] / 60000:>6.1f} {int(a['stages']):>6}"
                f" {int(a['in']):>9} {int(a['out']):>9}"
            )
        lines += ["", "Per stage (media / max USD):"]
        for stage, costs in sorted(by_stage.items()):
            avg = sum(costs) / len(costs)
            lines.append(f"  {stage:<10} n={len(costs):<3} avg={avg:.2f} max={max(costs):.2f}")
        lines += ["", "Per giorno (UTC):"]
        for day, cost in sorted(by_day.items()):
            lines.append(f"  {day}  {cost:.2f}")
        return "\n".join(lines)
