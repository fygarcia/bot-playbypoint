"""Run history: one JSON record per run in state/runs.json (newest last, capped)."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

KEEP = 300  # records kept

# Statuses that mean "the run did what it should" (green in the status report).
OK_STATUSES = {"BOOKED", "DRY_RUN_OK", "ALREADY_BOOKED", "NOTHING_TO_DO"}


@dataclass
class RunRecord:
    started: str             # ISO time, club timezone
    finished: str
    mode: str                # BOOK / DRY-RUN
    status: str              # RESULT status code
    program: str = ""
    target: str = ""
    total: str | None = None
    attempts: int = 0
    detail: str = ""
    profile: str = ""        # profile name ("default" = top-level account); "" in old records

    @property
    def ok(self) -> bool:
        return self.status in OK_STATUSES


class History:
    def __init__(self, path: Path):
        self.path = path

    def load(self) -> list[RunRecord]:
        try:
            rows = json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            return []
        fields = RunRecord.__dataclass_fields__
        return [RunRecord(**{k: v for k, v in r.items() if k in fields}) for r in rows
                if isinstance(r, dict)]

    def append(self, rec: RunRecord) -> None:
        rows = [asdict(r) for r in self.load()] + [asdict(rec)]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(rows[-KEEP:], indent=1), encoding="utf-8")
        tmp.replace(self.path)  # atomic swap: a crash never leaves half a file
