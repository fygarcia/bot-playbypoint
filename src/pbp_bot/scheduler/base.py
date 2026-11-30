"""Shared scheduler pieces: the spec, time-zone conversion and a safe subprocess helper."""
from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from ..config import PROJECT_DIR, Config, parse_hhmm
from ..schedule import run_weekdays


@dataclass
class ScheduleSpec:
    name: str                       # task / unit / label base name
    command: list[str]              # argv the scheduler executes
    workdir: Path
    log_path: Path                  # stdout/stderr of scheduled runs (launchd/cron)
    club_tz: str
    hour: int                       # booking time, club timezone
    minute: int
    club_weekdays: list[int]        # 0=Mon, club timezone
    local_tz: str | None = None     # None = this computer's zone (tests pin a zone here)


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
    # One OS scheduler entry serves every profile, so they must share the start time
    # (each profile still has its own weekdays / days_ahead / retry window).
    # Only profiles that really run count (a court-only config may ignore [booking]).
    times = {p.cfg.booking_time for p in cfg.enabled_profiles()} or {cfg.booking_time}
    if len(times) > 1:
        raise SystemExit(f"profiles use different booking_time values ({', '.join(sorted(times))}); "
                         "the built-in scheduler needs one time. Use the same booking_time, or run "
                         "`pbp-bot run --profile NAME` from your own scheduler per profile.")
    t = parse_hhmm(next(iter(times)), "booking_time")
    return ScheduleSpec(name=cfg.task_name, command=cmd, workdir=PROJECT_DIR,
                        log_path=(cfg.logs / "scheduler.out").resolve(), club_tz=cfg.timezone,
                        hour=t.hour, minute=t.minute, club_weekdays=run_weekdays(cfg))


def local_triggers(spec: ScheduleSpec, ref: date | None = None) -> dict[tuple[int, int], set[int]]:
    """Club-time run slots converted to THIS computer's local time.

    Returns {(local_hour, local_minute): {local weekdays}}. The weekday can shift when the
    PC is in another zone (00:01 New York = 21:01 the previous day in Los Angeles).
    """
    ref = ref or date.today()
    tz = ZoneInfo(spec.club_tz)
    out: dict[tuple[int, int], set[int]] = {}
    for w in spec.club_weekdays:
        d = ref + timedelta(days=(w - ref.weekday()) % 7)
        club_dt = datetime(d.year, d.month, d.day, spec.hour, spec.minute, tzinfo=tz)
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
