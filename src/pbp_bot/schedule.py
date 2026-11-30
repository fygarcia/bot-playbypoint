"""Pure date/program logic: which program(s) to book, for which date, and when runs happen.

Driven entirely by config:
  * each enabled program lists the weekdays of the sessions you want (target_weekdays);
  * the bot runs `days_ahead` days before each target day, at `booking_time` club time.

Example (days_ahead=2, morning=Mon-Fri, weekend=Sat):
  Sat/Sun/Mon/Tue/Wed runs -> morning session two days later; Thu run -> weekend (Sat);
  Fri run -> nothing (no program targets Sunday).
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from .config import Config, Program, parse_hhmm

ET = ZoneInfo("America/New_York")  # kept for backward compatibility of imports


def now_in(cfg: Config) -> datetime:
    """Current time in the club's timezone (run days are club days, not PC days)."""
    return datetime.now(cfg.tz)


def plan_all(cfg: Config, run_day: date) -> list[tuple[Program, date]]:
    """Every (program, target date) to book on a run on `run_day` (may be empty)."""
    target = run_day + timedelta(days=cfg.days_ahead)
    return [(p, target) for p in cfg.enabled_programs() if target.weekday() in p.target_weekdays]


def plan_for(cfg: Config, run_day: date) -> tuple[Program, date] | None:
    """First (program, target) for `run_day`, or None if nothing to book."""
    plans = plan_all(cfg, run_day)
    return plans[0] if plans else None


def program_for_target(cfg: Config, target: date) -> Program:
    """Program to use with a --date override: the enabled program that serves that weekday."""
    for p in cfg.enabled_programs():
        if target.weekday() in p.target_weekdays:
            return p
    raise SystemExit(f"no enabled program books {target:%A}s; pass --program explicitly")


def run_weekdays(cfg: Config) -> list[int]:
    """Club-time weekdays (0=Mon) on which the scheduler must start the bot."""
    days = set()
    for p in cfg.enabled_programs():
        days.update((w - cfg.days_ahead) % 7 for w in p.target_weekdays)
    return sorted(days)


def next_runs(cfg: Config, now: datetime, count: int = 7) -> list[tuple[datetime, Program, date]]:
    """The next `count` scheduled bookings: (run datetime in club tz, program, target date)."""
    t = parse_hhmm(cfg.booking_time, "booking_time")
    now = now.astimezone(cfg.tz)
    out: list[tuple[datetime, Program, date]] = []
    day = now.date()
    for _ in range(60):  # look ahead up to ~2 months; plenty for any weekly rule
        run_at = datetime(day.year, day.month, day.day, t.hour, t.minute, tzinfo=cfg.tz)
        if run_at > now:
            out.extend((run_at, p, tgt) for p, tgt in plan_all(cfg, day))
            if len(out) >= count:
                break
        day += timedelta(days=1)
    return out[:count]


def card_labels(target: date) -> tuple[str, str]:
    """Labels used by the site's date step: month header 'November 2026' and card name 'Mon 09'."""
    months = ["January", "February", "March", "April", "May", "June", "July", "August",
              "September", "October", "November", "December"]
    days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    # Built by hand (not strftime) so a non-English OS locale can never change the labels.
    return f"{months[target.month - 1]} {target.year}", f"{days[target.weekday()]} {target.day:02d}"
