"""Shared scheduler pieces: the spec, time-zone conversion and a safe subprocess helper."""
from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from ..config import PROJECT_DIR, Config, parse_hhmm
from ..schedule import run_slots, run_weekdays


@dataclass
class ScheduleSpec:
    name: str                       # task / unit / label base name
    command: list[str]              # argv the scheduler executes
    workdir: Path
    log_path: Path                  # stdout/stderr of scheduled runs (launchd/cron)
    club_tz: str
    hour: int                       # earliest booking time, club timezone
    minute: int
    club_weekdays: list[int]        # 0=Mon, club timezone: every day with any run
    local_tz: str | None = None     # None = this computer's zone (tests pin a zone here)
    # Every (hour, minute, club weekdays) the scheduler fires at. Empty = the single
    # slot (hour, minute, club_weekdays) above (backward compatible).
    slots: list[tuple[int, int, list[int]]] = field(default_factory=list)

    def run_slots(self) -> list[tuple[int, int, list[int]]]:
        """Every firing slot as (hour, minute, club weekdays), earliest first."""
        return sorted(self.slots) if self.slots else [(self.hour, self.minute, list(self.club_weekdays))]

    def times_label(self) -> str:
        """'00:01' or '00:01, 07:00' (club time) for descriptions and messages."""
        return ", ".join(f"{h:02d}:{m:02d}" for h, m, _ in self.run_slots())


@dataclass
class SchedState:
    backend: str
    installed: bool
    detail: str = ""
    next_run: str | None = None


def build_spec(cfg: Config, uv_path: str | None = None) -> ScheduleSpec:
    """Translate the config into what the OS scheduler needs."""
    uv = uv_path or shutil.which("uv") or "uv"
    cmd = [uv, "run", "--project", str(PROJECT_DIR), "pbp-bot", "run"]
    if cfg.config_path:
        cmd += ["--config", str(cfg.config_path)]
    # One OS scheduler entry serves every profile. Profiles may use different booking
    # times: the entry then gets one trigger per time, each on the weekdays a profile
    # with that time runs (`pbp-bot run` skips profiles whose window is not open yet).
    # Only profiles that really run count (a court-only config may ignore [booking]).
    by_time = run_slots(cfg)
    slots = []
    for hhmm, days in by_time.items():
        t = parse_hhmm(hhmm, "booking_time")
        slots.append((t.hour, t.minute, days))
    if not slots:  # nothing enabled: keep the old single (empty) slot for `show`
        t = parse_hhmm(cfg.booking_time, "booking_time")
        slots = [(t.hour, t.minute, [])]
    first = slots[0]
    return ScheduleSpec(name=cfg.task_name, command=cmd, workdir=PROJECT_DIR,
                        log_path=(cfg.logs / "scheduler.out").resolve(), club_tz=cfg.timezone,
                        hour=first[0], minute=first[1], club_weekdays=run_weekdays(cfg),
                        slots=slots)


def local_triggers(spec: ScheduleSpec, ref: date | None = None) -> dict[tuple[int, int], set[int]]:
    """Club-time run slots converted to THIS computer's local time.

    Returns {(local_hour, local_minute): {local weekdays}}. The weekday can shift when the
    PC is in another zone (00:01 New York = 21:01 the previous day in Los Angeles).
    """
    ref = ref or date.today()
    tz = ZoneInfo(spec.club_tz)
    out: dict[tuple[int, int], set[int]] = {}
    for hour, minute, weekdays in spec.run_slots():  # one entry per club booking time
        for w in weekdays:
            d = ref + timedelta(days=(w - ref.weekday()) % 7)
            club_dt = datetime(d.year, d.month, d.day, hour, minute, tzinfo=tz)
            if spec.local_tz:
                local = club_dt.astimezone(ZoneInfo(spec.local_tz))
            else:
                local = datetime.fromtimestamp(club_dt.timestamp())  # OS local rules for that instant
            out.setdefault((local.hour, local.minute), set()).add(local.weekday())
    return out


def tz_drift_warning(spec: ScheduleSpec, year: int | None = None) -> str | None:
    """Warn when PC-local and club time zones have different DST rules (times would drift)."""
    year = year or date.today().year
    a = local_triggers(spec, date(year, 1, 15))
    b = local_triggers(spec, date(year, 7, 15))
    if a != b:
        return ("This computer's time zone has different daylight-saving rules than the club "
                f"({spec.club_tz}). Re-run `uv run pbp-bot schedule install` after each DST change, "
                "or set the computer's time zone to the club's.")
    return None


def run(cmd: list[str], timeout: int = 30, **kw) -> subprocess.CompletedProcess:
    """Run a command, never raising for a missing binary (returns rc 127 instead)."""
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, **kw)
    except FileNotFoundError:
        return subprocess.CompletedProcess(cmd, 127, "", f"{cmd[0]}: not found")
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 124, "", f"{cmd[0]}: timed out")
